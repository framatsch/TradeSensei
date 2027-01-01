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


"""REST and MCP show the same net prices for a stored option spread."""

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.models.account import Account
from app.models.corporate_action import CorporateAction
from app.models.logical_execution import LogicalExecution
from app.models.trade import AssetClass, Direction, Trade
from tests.mcp_helpers import call, create_token
from tests.test_mcp_api import _create_portfolio_and_account
from tests.test_pat_api import _register_and_login

pytestmark = pytest.mark.integration

LONG, SHORT = Direction.LONG, Direction.SHORT
# strike, side, quantity, price, opens or closes
Leg = tuple[int, Direction, int, str, str]
OPENING: list[Leg] = [(675, SHORT, 1, "2.02", "O"), (670, LONG, 1, "1.35", "O")]
CLOSING: list[Leg] = [(675, LONG, 1, "2.10", "C"), (670, SHORT, 1, "1.37", "C")]
FIELDS = ("is_combo", "combo_units", "net_entry_price", "net_exit_price", "entry_price", "exit_price", "quantity")


class _World:
    """One user with an account, who reads trades over REST and MCP."""

    def __init__(self, client: AsyncClient, session: AsyncSession) -> None:
        self.client = client
        self.session = session

    async def setup(self) -> "_World":
        self.headers = await _register_and_login(self.client)
        self.portfolio_id, account_id = await _create_portfolio_and_account(self.client, self.headers, uuid.uuid4().hex[:6])
        account = await self.session.get(Account, uuid.UUID(account_id))
        assert account is not None
        self.owner = {"user_id": account.user_id, "account_id": account.id}
        self.token = str((await create_token(self.client, self.headers, ["trades:read"]))["token"])
        return self

    async def combo(self, legs: Sequence[Leg], *, asset_class: AssetClass = AssetClass.OPTION) -> str:
        closed = any(effect == "C" for *_, effect in legs)
        trade = Trade(
            **self.owner,
            symbol="SPY",
            direction=SHORT,
            is_combo=True,
            opened_at=datetime(2026, 8, 3, 14, tzinfo=UTC),
            closed_at=datetime(2026, 8, 5, 14, tzinfo=UTC) if closed else None,
            commission=Decimal(0),
            image_urls=[],
        )
        self.session.add(trade)
        await self.session.flush()
        for strike, side, quantity, price, effect in legs:
            self.session.add(
                LogicalExecution(
                    **self.owner,
                    trade_id=trade.id,
                    symbol="SPY",
                    conid=str(strike),
                    asset_class=asset_class,
                    direction=side,
                    quantity=Decimal(quantity),
                    price=Decimal(price),
                    multiplier=100,
                    currency="USD",
                    executed_at=datetime(2026, 8, 5 if effect == "C" else 3, 14, tzinfo=UTC),
                    open_close=effect,
                    origin="imported",
                    strike=Decimal(strike),
                    expiry=date(2026, 9, 18),
                    option_type="P",
                )
            )
        await self.session.flush()
        return str(trade.id)

    async def detail(self, trade_id: str) -> dict[str, Any]:
        response = await self.client.get(f"/api/v1/portfolios/{self.portfolio_id}/trades/{trade_id}", headers=self.headers)
        assert response.status_code == 200, response.text
        return dict(response.json()["data"])

    async def listed(self) -> dict[str, dict[str, Any]]:
        response = await self.client.get(f"/api/v1/portfolios/{self.portfolio_id}/trades", headers=self.headers)
        assert response.status_code == 200, response.text
        return {item["id"]: item for item in response.json()["data"]["items"]}


@pytest.fixture
async def world(client: AsyncClient, db_session: AsyncSession) -> _World:
    return await _World(client, db_session).setup()


@pytest.mark.parametrize(
    "legs,units,entry,exit_price",
    [
        ([*OPENING, *CLOSING], 1, "0.67", "-0.73"),
        (OPENING, 1, "0.67", None),
        ([*OPENING, (675, LONG, 1, "0", "C"), (670, SHORT, 1, "0", "C")], 1, "0.67", "0"),
        ([(675, SHORT, 100, "3", "O"), (670, LONG, 100, "1", "O")], 100, "2", None),
        ([(675, SHORT, 1, "200", "O"), (670, LONG, 1, "100", "O")], 1, "100", None),
        ([(675, SHORT, 1, "0.00000033", "O"), (670, LONG, 1, "0", "O")], 1, "0.00000033", None),
    ],
)
async def test_list_detail_and_mcp_return_the_same_net_prices(world: _World, legs: list[Leg], units: int, entry: str, exit_price: str | None) -> None:
    trade_id = await world.combo(legs)

    expected = dict(zip(FIELDS, (True, units, entry, exit_price, None, None, None), strict=True))
    responses = [await world.detail(trade_id), (await world.listed())[trade_id], await call(world.client, world.token, "get_trade", {"trade_id": trade_id})]

    for response in responses:
        assert {field: response[field] for field in FIELDS} == expected


async def test_combo_with_shares_has_no_net_prices(world: _World) -> None:
    trade_id = await world.combo(OPENING, asset_class=AssetClass.EQUITY)

    for response in (await world.detail(trade_id), await call(world.client, world.token, "get_trade", {"trade_id": trade_id})):
        assert [response[field] for field in FIELDS] == [True, None, None, None, None, None, None]


async def test_later_split_does_not_change_the_net_price(world: _World) -> None:
    trade_id = await world.combo([*OPENING, *CLOSING])
    world.session.add(CorporateAction(user_id=world.owner["user_id"], symbol="SPY", date=date(2026, 8, 20), ratio=Decimal(2)))
    await world.session.flush()

    for response in (await world.detail(trade_id), (await world.listed())[trade_id]):
        assert {Decimal(leg["quantity"]) for leg in response["legs"]} == {Decimal(2)}, "the split must reach the legs"
        assert (response["combo_units"], response["net_entry_price"], response["net_exit_price"]) == (1, "0.67", "-0.73")


async def test_queries_for_legs_do_not_grow_with_the_number_of_spreads(world: _World, db_connection: AsyncConnection) -> None:
    statements: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *_: object) -> None:
        if "FROM logical_executions" in statement:
            statements.append(statement)

    async def leg_queries(expected_trades: int) -> int:
        statements.clear()
        world.session.expunge_all()
        assert len(await world.listed()) == expected_trades
        return len(statements)

    event.listen(db_connection.sync_connection, "before_cursor_execute", record)
    try:
        await world.combo(OPENING)
        for_one = await leg_queries(1)
        await world.combo(OPENING)
        await world.combo(OPENING)
        assert await leg_queries(3) == for_one > 0
    finally:
        event.remove(db_connection.sync_connection, "before_cursor_execute", record)
