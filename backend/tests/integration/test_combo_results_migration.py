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

"""Migration a7d2f09c5e31: stored combo results and commission credits are corrected once."""

from __future__ import annotations

import importlib.util
import logging
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.broker_raw_transaction import BrokerRawTransaction
from app.models.corporate_action import CorporateAction
from app.models.logical_execution import LogicalExecution
from app.models.trade import AssetClass, Direction, Trade
from tests.integration.test_open_protected_trade_close import _seed

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_OPENED, _CLOSED = datetime(2026, 7, 1, 15, tzinfo=UTC), datetime(2026, 7, 20, 15, tzinfo=UTC)


class _Data:
    """Trades as an earlier version stored them, and the migration."""

    def __init__(self, session: AsyncSession, seed: Any) -> None:
        self.session = session
        self.owner = {"user_id": seed[0].id, "account_id": seed[2].id}

    async def trade(self, **values: Any) -> uuid.UUID:
        defaults: dict[str, Any] = {
            "symbol": "TLT",
            "direction": Direction.SHORT,
            "opened_at": _OPENED,
            "closed_at": _CLOSED,
            "currency": "USD",
            "is_combo": True,
        }
        trade = Trade(**self.owner, **{**defaults, **values})
        self.session.add(trade)
        await self.session.flush()
        return trade.id

    async def leg(self, trade_id: uuid.UUID | None, quantity: str, price: str, commission: str, **values: Any) -> uuid.UUID:
        """Add a leg; a negative quantity is a sale."""
        closing = values.get("open_close") == "C"
        defaults: dict[str, Any] = {
            "symbol": "TLT",
            "conid": "80",
            "asset_class": AssetClass.OPTION,
            "multiplier": 100,
            "open_close": "O",
            "origin": "imported",
            "executed_at": _CLOSED if closing else _OPENED,
            "source_id": f"raw-{uuid.uuid4()}",
        }
        amount = Decimal(quantity)
        leg = LogicalExecution(
            **self.owner,
            trade_id=trade_id,
            direction=Direction.LONG if amount > 0 else Direction.SHORT,
            quantity=abs(amount),
            price=Decimal(price),
            commission=Decimal(commission),
            **{**defaults, **values},
        )
        self.session.add(leg)
        await self.session.flush()
        return leg.id

    async def spread(self, trade_id: uuid.UUID) -> None:
        """Legs with the gross result (1.00 - 1.80) * 100 + (0.60 - 0.32) * 100 = -52 and commission 4."""
        await self.leg(trade_id, "-1", "1.00", "1")
        await self.leg(trade_id, "1", "0.32", "1", conid="75")
        await self.leg(trade_id, "1", "1.80", "1", open_close="C", pnl=Decimal("-82"))
        await self.leg(trade_id, "-1", "0.60", "1", open_close="C", conid="75", pnl=Decimal("26"))

    async def raw(self, commission: str, raw_data: dict[str, str], broker: str = "ibkr") -> str:
        raw_id = f"raw-{uuid.uuid4()}"
        self.session.add(
            BrokerRawTransaction(
                **self.owner,
                id=raw_id,
                broker_type=broker,
                symbol="TLT",
                asset_class="OPTION",
                direction="LONG",
                quantity=Decimal(1),
                price=Decimal(1),
                commission=Decimal(commission),
                executed_at=_CLOSED,
                currency="USD",
                raw_data=raw_data,
            )
        )
        await self.session.flush()
        return raw_id

    async def migrate(self) -> None:
        (path,) = (Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("a7d2f09c5e31_*.py")
        spec = importlib.util.spec_from_file_location("combo_results_migration", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        def upgrade(session: Any) -> None:
            with Operations.context(MigrationContext.configure(session.connection())):
                module.upgrade()

        await self.session.flush()
        await self.session.run_sync(upgrade)
        self.session.expire_all()

    async def result(self, trade_id: uuid.UUID) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
        row = (await self.session.execute(select(Trade.commission, Trade.pnl, Trade.net_pnl).where(Trade.id == trade_id))).one()
        return row[0], row[1], row[2]

    async def commission(self, leg_id: uuid.UUID) -> Decimal:
        return (await self.session.execute(select(LogicalExecution.commission).where(LogicalExecution.id == leg_id))).scalar_one()


@pytest_asyncio.fixture()
async def data(db_session: AsyncSession) -> _Data:
    return _Data(db_session, await _seed(db_session))


# What an earlier version stored for the legs of _Data.spread.
_WRONG = {"commission": Decimal(4), "pnl": Decimal(-56), "net_pnl": Decimal(-60)}


@pytest.mark.parametrize("documented", [False, True])
async def test_closed_spread_is_recalculated_and_keeps_its_documentation(data: _Data, documented: bool) -> None:
    trade_id = await data.trade(**_WRONG, is_manually_edited=documented, journal="My plan" if documented else None)
    await data.spread(trade_id)

    for _ in range(2):  # The second run changes nothing.
        await data.migrate()
        assert await data.result(trade_id) == (4, -52, -56)

    trade = await data.session.get(Trade, trade_id)
    assert trade is not None
    assert (trade.journal, trade.closed_at, trade.is_manually_edited) == ("My plan" if documented else None, _CLOSED, documented)


async def test_open_spread_and_single_trade_are_not_touched(data: _Data) -> None:
    open_id = await data.trade(commission=2, closed_at=None)
    await data.leg(open_id, "-1", "1.00", "1")
    single_id = await data.trade(is_combo=False, commission=2, pnl=7, net_pnl=5, quantity=1, entry_price=1)
    await data.leg(single_id, "1", "1.00", "1")
    await data.leg(single_id, "-1", "1.50", "1", open_close="C")

    await data.migrate()

    assert await data.result(open_id) == (2, None, None)
    assert await data.result(single_id) == (2, 7, 5)


@pytest.mark.parametrize("reason", ["leg_without_contract", "not_flat", "corporate_action", "no_legs", "no_opening_leg"])
async def test_spread_without_a_reliable_result_is_skipped(data: _Data, reason: str) -> None:
    trade_id = await data.trade(**_WRONG)
    if reason == "no_opening_leg":
        await data.leg(trade_id, "1", "1", "1", open_close="C")
        await data.leg(trade_id, "-1", "1", "1", open_close="C")
    elif reason != "no_legs":
        await data.spread(trade_id)
    if reason == "leg_without_contract":
        await data.leg(trade_id, "1", "1", "0", conid=None, origin="manual", source_id=None)
    elif reason == "not_flat":
        await data.leg(trade_id, "1", "1", "0")
    elif reason == "corporate_action":
        data.session.add(CorporateAction(user_id=data.owner["user_id"], symbol="TLT", date=date(2026, 7, 10), ratio=Decimal(2)))

    await data.migrate()

    assert await data.result(trade_id) == (4, -56, -60)


async def test_rounded_shares_count_as_whole_contracts(data: _Data) -> None:
    trade_id = await data.trade(**_WRONG)
    await data.leg(trade_id, "1", "1.00", "0")
    for _ in range(3):
        await data.leg(trade_id, "-0.33333333", "4.00", "0", open_close="C")

    await data.migrate()

    assert await data.result(trade_id) == (0, 300, 300)


async def test_second_run_changes_no_trade(data: _Data, caplog: pytest.LogCaptureFixture) -> None:
    """The average price has endless decimals, the column stores eight."""
    trade_id = await data.trade(**_WRONG)
    await data.leg(trade_id, "3", "1.00", "1")
    await data.leg(trade_id, "-2.99999999", "1.23456789", "1", open_close="C")
    await data.migrate()
    caplog.clear()

    with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
        await data.migrate()

    assert "changed=0" in caplog.text


async def test_deleted_leg_does_not_count(data: _Data) -> None:
    trade_id = await data.trade(**_WRONG)
    await data.spread(trade_id)
    await data.leg(trade_id, "1", "9", "9", deleted=True)

    await data.migrate()

    assert await data.result(trade_id) == (4, -52, -56)


async def test_credit_of_a_documented_single_trade(data: _Data) -> None:
    raw_id = await data.raw("0.21", {"ibCommission": "0.21"})
    trade_id = await data.trade(
        is_combo=False,
        is_manually_edited=True,
        quantity=1,
        entry_price=1,
        commission=Decimal("1.21"),
        pnl=50,
        net_pnl=Decimal("48.79"),
        direction=Direction.LONG,
    )
    await data.leg(trade_id, "1", "1.00", "1")
    leg_id = await data.leg(trade_id, "-1", "1.50", "0.21", open_close="C", source_id=raw_id)

    for _ in range(2):
        await data.migrate()
        assert await data.result(trade_id) == (Decimal("0.79"), 50, Decimal("49.21"))
        assert await data.commission(leg_id) == Decimal("-0.21")
        raw = await data.session.get(BrokerRawTransaction, raw_id, populate_existing=True)
        assert raw is not None and raw.commission == Decimal("-0.21")


async def test_credit_of_a_divided_execution(data: _Data) -> None:
    """The deleted original counts too, because the next import restores it."""
    raw_id = await data.raw("0.20", {"ibCommission": "0", "commission": "0.20"})
    root_id = await data.leg(None, "2", "1.80", "0.20", open_close="C", source_id=raw_id, deleted=True)
    first_id, second_id = await data.trade(**_WRONG), await data.trade(**_WRONG)
    shares = []
    for trade_id in (first_id, second_id):
        await data.leg(trade_id, "-1", "1.00", "1")
        shares.append(await data.leg(trade_id, "1", "1.80", "0.10", open_close="C", source_id=None, parent_id=root_id, origin="split"))

    await data.migrate()

    assert [await data.commission(leg_id) for leg_id in (root_id, *shares)] == [Decimal("-0.20"), Decimal("-0.10"), Decimal("-0.10")]
    # (1.00 - 1.80) * 100 = -80, commission 1 - 0.10
    assert await data.result(first_id) == await data.result(second_id) == (Decimal("0.90"), -80, Decimal("-80.90"))


async def test_credit_on_a_skipped_spread_changes_only_the_commission(data: _Data) -> None:
    raw_id = await data.raw("0.50", {"ibCommission": "0.50"})
    trade_id = await data.trade(commission=Decimal("1.50"), pnl=10, net_pnl=Decimal("8.50"))
    await data.leg(trade_id, "-1", "1", "1")
    await data.leg(trade_id, "2", "1", "0.50", open_close="C", source_id=raw_id)

    await data.migrate()

    assert await data.result(trade_id) == (Decimal("0.50"), 10, Decimal("9.50"))


@pytest.mark.parametrize(
    ("raw_data", "broker", "values"),
    [
        ({"ibCommission": "-0.21"}, "ibkr", {}),
        ({"ibCommission": "0.05", "commission": "-0.21"}, "ibkr", {}),
        ({}, "ibkr", {}),
        ({"ibCommission": "n/a"}, "ibkr", {}),
        ({"commission": "0.21"}, "schwab", {}),
        ({"ibCommission": "0.21"}, "ibkr", {"user_modified": True}),
    ],
    ids=["charge", "larger_charge", "no_value", "not_a_number", "other_broker", "changed_by_the_user"],
)
async def test_commission_that_is_not_changed(data: _Data, raw_data: dict[str, str], broker: str, values: dict[str, Any]) -> None:
    raw_id = await data.raw("0.21", raw_data, broker)
    trade_id = await data.trade(is_combo=False, quantity=1, entry_price=1, commission=Decimal("0.21"), pnl=50, net_pnl=Decimal("49.79"))
    leg_id = await data.leg(trade_id, "-1", "1.50", "0.21", open_close="C", source_id=raw_id, **values)

    await data.migrate()

    assert await data.commission(leg_id) == Decimal("0.21")
    assert await data.result(trade_id) == (Decimal("0.21"), 50, Decimal("49.79"))
