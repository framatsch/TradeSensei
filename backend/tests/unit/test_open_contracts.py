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
from app.utils.open_contracts import (
    contract_positions,
    has_open_contract,
    identify_contracts,
    match_positions,
    trade_combo_gross_pnl,
)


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


def _spread(broker_pnl: tuple[str | None, str | None] = (None, None)) -> list[LogicalExecution]:
    """TLT 80/75 put spread, opened at 0.30 and 0.03, closed at 0.81 and 0.02."""
    legs = [
        _option(SHORT, "1", "0.30", 1, conid="80", strike="80"),
        _option(LONG, "1", "0.03", 1, conid="75", strike="75"),
        _option(LONG, "1", "0.81", 2, conid="80", strike="80", open_close="C"),
        _option(SHORT, "1", "0.02", 2, conid="75", strike="75", open_close="C"),
    ]
    for leg, pnl in zip(legs[2:], broker_pnl, strict=True):
        leg.pnl = Decimal(pnl) if pnl is not None else None
    for leg in legs:
        leg.origin = "imported"
    return legs


@pytest.mark.parametrize("broker_pnl", [("-53", "-3"), ("0", "0"), (None, None)])
def test_combo_pnl_does_not_depend_on_broker_values(broker_pnl: tuple[str | None, str | None]) -> None:
    assert trade_combo_gross_pnl(_spread(broker_pnl)) == Decimal("-52.00")


def test_combo_pnl_does_not_depend_on_the_order_of_the_rows() -> None:
    assert trade_combo_gross_pnl(_spread()[::-1]) == Decimal("-52.00")


def test_combo_pnl_covered_call_uses_multiplier_of_each_leg() -> None:
    legs = [
        _stock(LONG, "100", "150", 1, conid="S"),
        _option(SHORT, "1", "5", 1, conid="C"),
        _stock(SHORT, "100", "155", 2, conid="S"),
        _option(LONG, "1", "2", 2, conid="C", open_close="C"),
    ]
    assert trade_combo_gross_pnl(legs) == Decimal("800")


def test_combo_pnl_ratio_spread() -> None:
    legs = [
        _option(SHORT, "1", "5", 1, conid="500", strike="500"),
        _option(LONG, "2", "2", 1),
        _option(LONG, "1", "6", 2, conid="500", strike="500", open_close="C"),
        _option(SHORT, "1", "3", 3, open_close="C"),
        _option(SHORT, "1", "1", 4, open_close="C"),
    ]
    # -100 on the short leg, +100 and -100 on the two long ones.
    assert trade_combo_gross_pnl(legs) == Decimal("-100")


def test_combo_pnl_partly_closed_contract_takes_oldest_opening_first() -> None:
    legs = [_option(LONG, "1", "3", 1), _option(LONG, "1", "4", 2), _option(SHORT, "1", "5", 3, open_close="C")]
    assert trade_combo_gross_pnl(legs) == Decimal("200")


def test_combo_pnl_exercised_leg_loses_its_premium() -> None:
    legs = [_option(LONG, "1", "0.12", 1), _option(SHORT, "1", "0", 2, open_close="C")]
    assert trade_combo_gross_pnl(legs) == Decimal("-12.00")


@pytest.mark.parametrize("opened,closed", [(["2"], ["0.66666667"] * 3), (["0.33333333"] * 3, ["1"]), (["1"], ["0.33333333"] * 3)])
def test_combo_pnl_of_divided_execution_equals_whole_contracts(opened: list[str], closed: list[str]) -> None:
    legs = [_option(LONG, quantity, "1", 1) for quantity in opened] + [_option(SHORT, quantity, "4", 2, open_close="C") for quantity in closed]

    assert trade_combo_gross_pnl(legs) == Decimal("600" if opened == ["2"] else "300")
    assert not has_open_contract(legs)


def test_combo_pnl_without_opening_leg_is_unknown() -> None:
    legs = _spread(("-53", "-3"))[2:]
    assert trade_combo_gross_pnl(legs) is None


def test_combo_pnl_of_overclosed_contract_is_unknown() -> None:
    legs = [_option(LONG, "1", "3", 1), _option(SHORT, "2", "5", 3, open_close="C")]
    assert trade_combo_gross_pnl(legs) is None


def test_combo_pnl_without_a_close_is_unknown() -> None:
    assert trade_combo_gross_pnl(_spread()[:2]) is None


def test_combo_pnl_manual_leg_without_contract_adds_its_own_value() -> None:
    manual = _stock(LONG, "1", "1", 2)
    manual.origin = "manual"
    legs = [*_spread(("-53", "-3")), manual]

    assert trade_combo_gross_pnl(legs) == Decimal("-52.00")
    manual.pnl = Decimal("10")
    assert trade_combo_gross_pnl(legs) == Decimal("-42.00")


def test_combo_pnl_imported_leg_without_contract_is_unknown() -> None:
    imported = _stock(LONG, "1", "1", 2)
    imported.origin = "imported"
    imported.pnl = Decimal("10")
    assert trade_combo_gross_pnl([*_spread(), imported]) is None
