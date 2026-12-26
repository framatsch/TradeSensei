# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Tests for ``import_from_broker`` and the import state in ``list_accounts``.

The broker is simulated, everything else is real: each request has its own
database session, as in production.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
import uvicorn
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.constants import (
    SCHEDULED_SYNC_TIMEOUT_SECONDS,
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_CLIENT_ID_KEY,
    SNAPTRADE_CONSUMER_KEY_KEY,
)
from app.core.exceptions import FlexAPIError
from app.main import app
from app.models.account import Account, AccountType
from app.models.account_property import AccountProperty
from app.models.broker_import_run import BrokerImportRun
from app.models.logical_execution import LogicalExecution
from app.models.trade import Trade
from app.schemas.broker import BrokerSyncResult
from app.services.audit_service import AuditEventService
from app.services.broker_service import BrokerService
from app.services.brokers.contracts import FetchedPayload, SyncWindow
from app.services.brokers.ibkr.adapter import IBKRRemoteSync
from app.services.import_service import ImportService
from app.utils.encryption import encrypt_token
from tests.integration.test_scheduled_sync_integration import _IBKR_XML, _cleanup_users
from tests.mcp_helpers import call, call_legacy, create_token
from tests.test_mcp_api import _create_portfolio_and_account
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

_FLEX_TOKEN = "987654321012345678"
_BUSY = "The account is busy with another import or change. Try again in a few minutes."
_TIME_LIMIT = timedelta(seconds=SCHEDULED_SYNC_TIMEOUT_SECONDS)


@dataclass
class _World:
    client: AsyncClient
    sessions: async_sessionmaker[AsyncSession]
    user_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass
class _User:
    world: _World
    headers: dict[str, str]
    user_id: uuid.UUID
    portfolio_id: str
    account_id: str
    token: dict[str, Any]

    async def start(self, account_id: str | None = None, **arguments: Any) -> dict[str, Any]:
        return await call(self.world.client, self.token["token"], "import_from_broker", {"account_id": account_id or self.account_id, **arguments})

    async def runs(self) -> list[BrokerImportRun]:
        async with self.world.sessions() as session:
            stmt = select(BrokerImportRun).where(BrokerImportRun.user_id == self.user_id).order_by(BrokerImportRun.started_at)
            return list((await session.execute(stmt)).scalars())

    async def add_run(self, status: str, age: timedelta, trigger: str = "manual") -> None:
        async with self.world.sessions() as session:
            started_at = datetime.now(UTC) - age
            slot = started_at.date() if trigger == "scheduled" else None
            session.add(
                BrokerImportRun(
                    account_id=uuid.UUID(self.account_id), user_id=self.user_id, trigger=trigger, status=status, started_at=started_at, slot_date=slot
                )
            )
            await session.commit()

    async def trade_count(self) -> int:
        async with self.world.sessions() as session:
            return int(await session.scalar(select(func.count()).select_from(Trade).where(Trade.user_id == self.user_id)) or 0)

    async def add_ibkr_account(self, name: str) -> str:
        _, account_id = await _create_portfolio_and_account(self.world.client, self.headers, name)
        async with self.world.sessions() as session:
            await session.execute(
                update(Account).where(Account.id == uuid.UUID(account_id)).values(type=AccountType.IBKR, portfolio_id=uuid.UUID(self.portfolio_id))
            )
            for key, value in (("flex_token", _FLEX_TOKEN), ("flex_query_id", "4242")):
                session.add(AccountProperty(account_id=uuid.UUID(account_id), key=key, value=encrypt_token(value)))
            await session.commit()
        return account_id

    async def state(self) -> dict[str, Any]:
        accounts = (await call(self.world.client, self.token["token"], "list_accounts"))["accounts"]
        (account,) = [account for account in accounts if account["id"] == self.account_id]
        return {"can_import": account["can_import"], "last_import": account["last_import"]}


@pytest_asyncio.fixture()
async def world(engine: object, setup_database: None) -> AsyncGenerator[_World]:
    del setup_database
    assert isinstance(engine, AsyncEngine)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        result = _World(client, async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False))
        yield result
        await _cleanup_users(result.sessions, *result.user_ids)


async def _new_user(world: _World) -> _User:
    headers = await _register_and_login(world.client)
    user_id = uuid.UUID((await world.client.get("/api/v1/users/me", headers=headers)).json()["data"]["id"])
    world.user_ids.append(user_id)
    portfolio_id, _ = await _create_portfolio_and_account(world.client, headers, "Main")
    user = _User(world, headers, user_id, portfolio_id, "", await create_token(world.client, headers))
    user.account_id = await user.add_ibkr_account("IBKR")
    return user


@pytest_asyncio.fixture()
async def user(world: _World) -> _User:
    return await _new_user(world)


class _Broker:
    """Answers each fetch with the same export, or raises ``error``."""

    def __init__(self) -> None:
        self.windows: list[SyncWindow] = []
        self.error: Exception | None = None
        self.asked = asyncio.Event()
        self.may_answer = asyncio.Event()
        self.may_answer.set()

    async def fetch(self, _account: Account, window: SyncWindow, _session: AsyncSession) -> FetchedPayload:
        self.windows.append(window)
        self.asked.set()
        await self.may_answer.wait()
        if self.error is not None:
            raise self.error
        return FetchedPayload(content=_IBKR_XML, filename="flex.xml")


@pytest_asyncio.fixture()
async def broker() -> AsyncGenerator[_Broker]:
    simulated = _Broker()

    async def fetch(_self: IBKRRemoteSync, account: Account, window: SyncWindow, session: AsyncSession) -> FetchedPayload:
        return await simulated.fetch(account, window, session)

    with patch.object(IBKRRemoteSync, "fetch", fetch):
        yield simulated


async def test_new_trades_are_imported_once_on_both_transports(user: _User, broker: _Broker) -> None:
    first = await user.start()
    second = await call_legacy(user.world.client, user.token, "import_from_broker", {"account_id": user.account_id, "days": 365})

    assert set(first) == {"imported_count", "skipped_count", "warnings"}
    assert (first["imported_count"], second["imported_count"], await user.trade_count()) == (1, 0, 1)
    assert [window.days for window in broker.windows] == [30, 365]
    assert [(run.trigger, run.status, run.trades_created) for run in await user.runs()] == [("manual", "success", 1), ("manual", "success", 0)]
    state = await user.state()
    assert state["can_import"] is True
    assert (state["last_import"]["status"], state["last_import"]["trades_created"], state["last_import"]["error_message"]) == ("success", 0, None)


@pytest.mark.parametrize("arguments", [{"days": 0}, {"days": 366}, {"days": "x"}, {"overwrite_manually_edited": True}, {"from_date": "20200101"}], ids=str)
async def test_invalid_arguments_start_nothing(user: _User, broker: _Broker, arguments: dict[str, Any]) -> None:
    assert (await user.start(**arguments))["code"] == -32602
    assert broker.windows == [] and await user.runs() == []


async def test_edited_trades_are_not_overwritten(user: _User, broker: _Broker) -> None:
    await user.start()
    async with user.world.sessions() as session:
        await session.execute(update(Trade).where(Trade.user_id == user.user_id).values(is_manually_edited=True, entry_price=1))
        await session.commit()

    await user.start()

    async with user.world.sessions() as session:
        assert await session.scalar(select(Trade.entry_price).where(Trade.user_id == user.user_id)) == 1


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"is_active": False}, "inactive"),
        ({"type": AccountType.MANUAL}, "no automatic import"),
        ({"portfolio_id": None}, "no portfolio"),
        ({}, "No broker access"),
    ],
    ids=["inactive", "manual", "no portfolio", "no access data"],
)
async def test_account_without_automatic_import_is_refused(user: _User, broker: _Broker, change: dict[str, Any], reason: str) -> None:
    async with user.world.sessions() as session:
        if change:
            await session.execute(update(Account).where(Account.id == uuid.UUID(user.account_id)).values(**change))
        else:
            for item in (await session.execute(select(AccountProperty).where(AccountProperty.account_id == uuid.UUID(user.account_id)))).scalars():
                await session.delete(item)
        await session.commit()

    assert reason in (await user.start())["message"]
    assert broker.windows == [] and await user.runs() == []
    if "is_active" not in change:
        assert await user.state() == {"can_import": False, "last_import": None}


async def test_errors_and_warnings_of_the_import_are_returned(user: _User) -> None:
    result = BrokerSyncResult(imported_count=2, skipped_count=1, errors=["Row 3 is invalid."], warnings=["Trade X was kept."])

    with patch.object(BrokerService, "_sync_account_core", AsyncMock(return_value=(result, 5))):
        answer = await user.start()

    assert answer == {"imported_count": 2, "skipped_count": 1, "warnings": ["Row 3 is invalid.", "Trade X was kept."]}


async def test_snaptrade_account_needs_access_data_and_a_linked_account(user: _User) -> None:
    keys = [SNAPTRADE_CLIENT_ID_KEY, SNAPTRADE_CONSUMER_KEY_KEY, SNAPTRADE_ACCOUNT_ID_KEY, SNAPTRADE_AUTHORIZATION_ID_KEY]
    async with user.world.sessions() as session:
        await session.execute(update(Account).where(Account.id == uuid.UUID(user.account_id)).values(type=AccountType.SNAPTRADE))
        await session.commit()

    for key in keys:
        assert (await user.state())["can_import"] is False
        assert "No broker access" in (await user.start())["message"]
        async with user.world.sessions() as session:
            session.add(AccountProperty(account_id=uuid.UUID(user.account_id), key=key, value=encrypt_token("value")))
            await session.commit()

    assert (await user.state())["can_import"] is True
    assert await user.runs() == []


async def test_account_outside_the_limit_is_not_found(user: _User, broker: _Broker) -> None:
    other_account = await user.add_ibkr_account("Other")
    user.token = await create_token(user.world.client, user.headers, account_ids=[user.account_id])

    assert (await user.start(other_account))["message"] == f"Account {other_account} not found."
    assert broker.windows == [] and await user.runs() == []
    assert (await user.start())["imported_count"] == 1


async def test_duplicate_outside_the_limit_gives_the_same_result_as_the_web_ui(world: _World, broker: _Broker) -> None:
    async def stored(user: _User) -> list[Any]:
        async with world.sessions() as session:
            trades = select(Account.name, Trade.symbol, Trade.quantity, Trade.entry_price).join(Account, Account.id == Trade.account_id)
            legs = select(Account.name, LogicalExecution.symbol, LogicalExecution.quantity).join(Account, Account.id == LogicalExecution.account_id)
            return [
                sorted(map(tuple, (await session.execute(trades.where(Trade.user_id == user.user_id))).all())),
                sorted(map(tuple, (await session.execute(legs.where(LogicalExecution.user_id == user.user_id))).all())),
            ]

    outcomes = []
    for limited in (False, True):
        user = await _new_user(world)
        other_account = await user.add_ibkr_account("Other")
        assert (await user.start(other_account))["imported_count"] == 1
        if limited:
            user.token = await create_token(world.client, user.headers, account_ids=[user.account_id])
            result = await user.start()
        else:
            answer = await world.client.post(f"/api/v1/broker/sync/{user.account_id}", headers=user.headers)
            assert answer.status_code == 200, answer.text
            result = answer.json()["data"]
        outcomes.append((result["imported_count"], result["skipped_count"], await stored(user)))
    assert outcomes[0] == outcomes[1]


@pytest.mark.parametrize("trigger", ["manual", "scheduled"])
async def test_running_import_is_refused_until_the_time_limit(user: _User, broker: _Broker, trigger: str) -> None:
    await user.add_run("running", _TIME_LIMIT - timedelta(minutes=1), trigger)

    assert (await user.start())["message"] == _BUSY
    assert broker.windows == [] and len(await user.runs()) == 1
    assert (await user.state())["last_import"]["status"] == "running"


async def test_interrupted_import_does_not_block(user: _User, broker: _Broker) -> None:
    await user.add_run("running", _TIME_LIMIT + timedelta(minutes=1))

    last_import = (await user.state())["last_import"]
    assert (last_import["status"], last_import["error_message"], last_import["finished_at"]) == ("interrupted", "Interrupted", None)
    assert (await user.start())["imported_count"] == 1
    assert len(broker.windows) == 1


async def test_calls_at_once_ask_the_broker_once(user: _User, broker: _Broker) -> None:
    broker.may_answer.clear()
    calls = [asyncio.create_task(user.start()) for _ in range(4)]
    done, pending = await _wait_for(calls, 3)
    assert [task.result()["message"] for task in done] == [_BUSY] * 3
    broker.may_answer.set()
    (winner,) = pending
    assert (await winner)["imported_count"] == 1
    assert (len(broker.windows), len(await user.runs()), await user.trade_count()) == (1, 1, 1)


async def _wait_for(tasks: list[asyncio.Task[dict[str, Any]]], count: int) -> tuple[set[asyncio.Task[Any]], set[asyncio.Task[Any]]]:
    async with asyncio.timeout(10):
        while sum(task.done() for task in tasks) < count:
            await asyncio.sleep(0.01)
    return {task for task in tasks if task.done()}, {task for task in tasks if not task.done()}


async def test_second_call_while_the_broker_is_asked(user: _User, broker: _Broker) -> None:
    broker.may_answer.clear()
    first = asyncio.create_task(user.start())
    await asyncio.wait_for(broker.asked.wait(), 10)

    assert (await asyncio.wait_for(user.start(), 10))["message"] == _BUSY

    broker.may_answer.set()
    assert (await first)["imported_count"] == 1
    assert (len(broker.windows), len(await user.runs())) == (1, 1)


async def test_second_call_while_trades_are_stored(user: _User, broker: _Broker) -> None:
    """The first import has written its trades and holds the lock on the account, but has not committed."""
    stored, may_commit = asyncio.Event(), asyncio.Event()
    original: Callable[..., Awaitable[Any]] = ImportService.import_trades

    async def import_and_wait(self: ImportService, *args: Any, **kwargs: Any) -> Any:
        result = await original(self, *args, **kwargs)
        stored.set()
        await may_commit.wait()
        return result

    with patch.object(ImportService, "import_trades", import_and_wait):
        first = asyncio.create_task(user.start())
        await asyncio.wait_for(stored.wait(), 10)
        # The lock alone is enough, whatever the run says.
        async with user.world.sessions() as session:
            await session.execute(update(BrokerImportRun).where(BrokerImportRun.user_id == user.user_id).values(started_at=datetime.now(UTC) - 2 * _TIME_LIMIT))
            await session.commit()
        assert (await asyncio.wait_for(user.start(), 10))["message"] == _BUSY
        may_commit.set()
        assert (await first)["imported_count"] == 1
    assert (len(broker.windows), len(await user.runs()), await user.trade_count()) == (1, 1, 1)


async def test_account_that_is_being_changed_is_refused_without_waiting(user: _User, broker: _Broker) -> None:
    async with user.world.sessions() as session:
        await session.execute(select(Account.id).where(Account.id == uuid.UUID(user.account_id)).with_for_update(key_share=True))
        assert (await asyncio.wait_for(user.start(), 10))["message"] == _BUSY
    assert broker.windows == [] and await user.runs() == []


async def test_import_in_the_web_ui_ignores_a_running_import(user: _User, broker: _Broker) -> None:
    await user.add_run("running", timedelta(minutes=1))

    answer = await user.world.client.post(f"/api/v1/broker/sync/{user.account_id}", headers=user.headers)

    assert (answer.status_code, answer.json()["data"]["imported_count"]) == (200, 1)


async def test_check_for_a_running_import_needs_recorded_runs(user: _User) -> None:
    async with user.world.sessions() as session:
        with pytest.raises(ValueError, match="recorded runs"):
            await BrokerService(session, record_manual_runs=False).sync_account(uuid.UUID(user.account_id), user.user_id, refuse_if_running=True)


_URL = f"https://flex.example.com/service?t={_FLEX_TOKEN}&q=4242"


@pytest.mark.parametrize(
    "error",
    [
        httpx.HTTPStatusError(f"503 for url {_URL}", request=httpx.Request("GET", _URL), response=httpx.Response(503)),
        httpx.HTTPStatusError(f"401 for url {_URL}", request=httpx.Request("GET", _URL), response=httpx.Response(401)),
        httpx.ConnectError(f"cannot connect to {_URL}"),
        FlexAPIError(f"Token {_FLEX_TOKEN} has expired"),
        RuntimeError(f"unexpected answer of {_URL}"),
        TimeoutError(),
    ],
    ids=["unavailable", "refused", "no connection", "expired", "unexpected", "timeout"],
)
async def test_failure_states_the_stored_reason_without_access_data(user: _User, broker: _Broker, error: Exception) -> None:
    broker.error = error

    answer = await user.start()

    (run,) = await user.runs()
    assert (run.status, answer["message"]) == ("failed", run.error_message)
    assert answer["code"] == -32602
    last_import = (await user.state())["last_import"]
    assert (last_import["status"], last_import["error_message"]) == ("failed", run.error_message)
    for text in (json.dumps(answer), json.dumps(last_import)):
        assert _FLEX_TOKEN not in text and "flex.example.com" not in text
    broker.error = None
    assert (await user.start())["imported_count"] == 1


async def test_failure_while_storing_leaves_no_trades(user: _User, broker: _Broker) -> None:
    original: Callable[..., Awaitable[Any]] = ImportService.import_trades

    async def import_and_fail(self: ImportService, *args: Any, **kwargs: Any) -> Any:
        await original(self, *args, **kwargs)
        raise RuntimeError(f"failed at {_URL}")

    with patch.object(ImportService, "import_trades", import_and_fail):
        answer = await user.start()

    assert _FLEX_TOKEN not in answer["message"] and "flex.example.com" not in answer["message"]
    assert await user.trade_count() == 0
    assert [run.status for run in await user.runs()] == ["failed"]


async def test_each_started_import_writes_one_audit_entry(user: _User, broker: _Broker) -> None:
    events: list[dict[str, Any]] = []
    original = AuditEventService.create_audit_event

    def record(self: AuditEventService, **fields: Any) -> dict[str, Any]:
        event = original(self, **fields)
        if event["action"].startswith("import."):
            events.append(event)
        return event

    with patch.object(AuditEventService, "create_audit_event", record):
        await user.start()
        broker.error = RuntimeError(_URL)
        await user.start()
        await user.add_run("running", timedelta(0))
        await user.start()

    assert [event["action"] for event in events] == ["import.completed", "import.failed"]
    for event, count in zip(events, (1, 0), strict=True):
        metadata = event["metadata"]
        assert (metadata["account_id"], metadata["token_id"], metadata["imported_count"]) == (user.account_id, user.token["id"], count)
    assert _FLEX_TOKEN not in str(events) and user.token["token"] not in str(events)


async def test_import_state_is_shown_only_with_the_permission(user: _User, broker: _Broker) -> None:
    await user.start()
    reader = await create_token(user.world.client, user.headers, ["playbooks:read"])

    accounts = (await call(user.world.client, reader["token"], "list_accounts"))["accounts"]

    assert len(accounts) == 2
    for account in accounts:
        assert not {"can_import", "last_import", "has_api_keys"} & set(account)


@pytest.mark.parametrize("account_type", list(AccountType))
async def test_list_accounts_filters_by_every_account_type(user: _User, account_type: AccountType) -> None:
    async with user.world.sessions() as session:
        await session.execute(update(Account).where(Account.id == uuid.UUID(user.account_id)).values(type=account_type))
        await session.commit()

    found = await call(user.world.client, user.token["token"], "list_accounts", {"broker": account_type.value})

    assert user.account_id in [account["id"] for account in found["accounts"]]


@pytest_asyncio.fixture()
async def server_url(world: _World) -> AsyncGenerator[str]:
    """Run the application in a real server: only there a client can close its connection."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_config=None))
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(10):
        while not server.started:
            await asyncio.sleep(0.01)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    await task


@pytest.mark.parametrize("accept", ["application/json", "application/json, text/event-stream"])
async def test_import_continues_after_the_client_gave_up(user: _User, broker: _Broker, server_url: str, accept: str) -> None:
    broker.may_answer.clear()
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "import_from_broker", "arguments": {"account_id": user.account_id}}}
    async with AsyncClient(base_url=server_url, headers={"Authorization": f"Bearer {user.token['token']}", "Accept": accept}) as impatient:
        request = asyncio.create_task(impatient.post("/mcp", json=message, timeout=60))
        await asyncio.wait_for(broker.asked.wait(), 10)
        request.cancel()
        with suppress(asyncio.CancelledError):
            await request
    # Time for the server to notice the closed connection.
    await asyncio.sleep(0.2)
    assert (await user.state())["last_import"]["status"] == "running"

    broker.may_answer.set()

    async with asyncio.timeout(10):
        while (last_import := (await user.state())["last_import"])["status"] == "running":
            await asyncio.sleep(0.05)
    assert (last_import["status"], last_import["trades_created"], await user.trade_count()) == ("success", 1, 1)
