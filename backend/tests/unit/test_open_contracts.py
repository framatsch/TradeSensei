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

"""Unit tests for open quantity and entry price per contract."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.models.logical_execution import LogicalExecution
from app.models.trade import AssetClass, Direction
from app.utils.open_contracts import contract_positions, has_open_contract, identify_contracts, match_positions


def _option(
    side: Direction,
    quantity: str,
    price: str,
    day: int,
    *,
    conid: str | None = "495",
    strike: str | None = "495",
    open_close: str | None = "O",
) -> LogicalExecution:
    return LogicalExecution(
        id=uuid.uuid4(),
        symbol="SPY",
        conid=conid,
        asset_class=AssetClass.OPTION,
        direction=side,
        quantity=Decimal(quantity),
        price=Decimal(price),
        multiplier=100,
        executed_at=datetime(2026, 8, day, 14, tzinfo=UTC),
        open_close=open_close,
        expiry=date(2026, 12, 18) if strike else None,
        option_type="P" if strike else None,
        strike=Decimal(strike) if strike else None,
    )


def _stock(side: Direction, quantity: str, price: str, day: int, conid: str | None = None) -> LogicalExecution:
    leg = _option(side, quantity, price, day, conid=conid, strike=None, open_close=None)
    leg.asset_class = AssetClass.EQUITY
    leg.multiplier = 1
    return leg


LONG, SHORT = Direction.LONG, Direction.SHORT


def test_contract_positions_partly_closed_contract_uses_first_in_first_out_entry() -> None:
    legs = [_option(LONG, "2", "3.00", 1), _option(LONG, "1", "3.60", 2), _option(SHORT, "1", "3.10", 3, open_close="C")]

    position = contract_positions(legs)["495"]

    assert position.side == LONG
    assert position.open_quantity == 2
    assert position.entry_price(Decimal(2), Decimal(1)) == Decimal("3.30")
    assert position.closing_pnl(Decimal(0), Decimal(2), Decimal(1)) == Decimal(-660)


def test_closing_pnl_of_short_contract_is_reversed() -> None:
    position = contract_positions([_option(SHORT, "1", "5.00", 1)])["495"]

    assert position.closing_pnl(Decimal("2.00"), Decimal(1), Decimal(0)) == Decimal(300)


def test_contract_positions_ratio_spread_has_open_quantity_per_contract() -> None:
    legs = [
        _option(SHORT, "1", "5", 1, conid="500", strike="500"),
        _option(LONG, "2", "3", 1),
        _option(SHORT, "1", "2", 2, open_close="C"),
    ]

    positions = contract_positions(legs)

    assert {contract: (item.side, item.open_quantity) for contract, item in positions.items()} == {"500": (SHORT, 1), "495": (LONG, 1)}


def test_contract_positions_same_second_takes_opening_leg_first() -> None:
    legs = [_option(SHORT, "1", "2", 1, open_close="C"), _option(LONG, "1", "3", 1)]

    assert contract_positions(legs)["495"].side == LONG


def test_identify_contracts_without_conid_uses_option_terms() -> None:
    legs = [_option(LONG, "1", "3", 1, conid=None), _option(LONG, "1", "3", 1, conid=None, strike="500.00000000")]

    assert identify_contracts(legs) == ["SPY 2026-12-18 P 495", "SPY 2026-12-18 P 500"]


def test_identify_contracts_takes_conid_from_leg_with_same_terms() -> None:
    legs = [_option(LONG, "1", "3", 1), _option(SHORT, "1", "0", 2, conid=None, open_close=None)]

    assert identify_contracts(legs) == ["495", "495"]
    assert not has_open_contract(legs)


def test_contract_positions_spread_leg_without_identity_is_refused() -> None:
    legs = [_option(SHORT, "1", "5", 1, conid="500", strike="500"), _option(LONG, "1", "3", 1, conid=None, strike=None)]

    with pytest.raises(ValueError, match="cannot be assigned to a contract"):
        contract_positions(legs)
    assert has_open_contract(legs)


def test_contract_positions_single_contract_needs_no_identity() -> None:
    legs = [_stock(LONG, "10", "100", 1), _stock(SHORT, "4", "110", 2)]

    position = contract_positions(legs, single_contract_side=LONG)["SPY"]

    assert position.open_quantity == 6


def test_contract_positions_single_contract_with_two_conids_is_refused() -> None:
    legs = [_stock(LONG, "10", "100", 1, "1"), _stock(LONG, "4", "110", 2, "2")]

    with pytest.raises(ValueError, match="more than one contract"):
        contract_positions(legs, single_contract_side=LONG)


def test_entry_price_of_more_than_open_is_refused() -> None:
    position = contract_positions([_option(LONG, "1", "3", 1)])["495"]

    with pytest.raises(ValueError, match="units left to close"):
        position.entry_price(Decimal(2), Decimal(0))


def test_match_positions_assigns_legs_of_other_trades() -> None:
    options = contract_positions([_option(LONG, "1", "3", 1)])
    others = [_option(SHORT, "1", "0", 2), _option(SHORT, "1", "0", 2, conid=None), _option(SHORT, "1", "0", 2, conid="500", strike="500")]
    assert match_positions(options, others) == ["495", "495", None]

    shares = contract_positions([_stock(LONG, "10", "100", 1)], single_contract_side=LONG)
    assert match_positions(shares, [_stock(SHORT, "10", "100", 2, "1"), _option(SHORT, "1", "0", 2)]) == ["SPY", None]


def test_contract_positions_closing_leg_with_earlier_time_does_not_open_the_contract() -> None:
    closing = _option(Direction.SHORT, "1", "0", 1, open_close="C")
    opening = _option(Direction.LONG, "1", "3", 5)

    position = contract_positions([closing, opening])["495"]

    assert (position.side, position.opening, position.closing) == (Direction.LONG, (opening,), (closing,))


def test_contract_positions_orders_fills_of_the_same_second_by_broker_id() -> None:
    first, second = _option(Direction.LONG, "1", "3.00", 1), _option(Direction.LONG, "1", "3.60", 1)
    first.source_id, second.source_id = "ibkr:1", "ibkr:2"

    for legs in ([first, second], [second, first]):
        assert contract_positions(legs)["495"].entry_price(Decimal(1), Decimal(1)) == Decimal("3.60")
