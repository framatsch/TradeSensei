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


"""Unit tests for the net entry and exit price of option spreads."""

import random
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.models.logical_execution import LogicalExecution
from app.models.trade import AssetClass, Direction, Trade
from app.utils.open_contracts import ComboNetPrices, combo_net_prices, trade_combo_gross_pnl

LONG, SHORT = Direction.LONG, Direction.SHORT
EMPTY = ComboNetPrices()


def _leg(
    strike: str,
    side: Direction,
    quantity: str,
    price: str,
    *,
    day: int = 1,
    closing: bool = False,
    expiry: date = date(2026, 12, 18),
    option_type: str = "P",
) -> LogicalExecution:
    return LogicalExecution(
        id=uuid.uuid4(),
        symbol="SPY",
        conid=f"{expiry:%m%d}{option_type}{strike}",
        asset_class=AssetClass.OPTION,
        direction=side,
        quantity=Decimal(quantity),
        price=Decimal(price),
        multiplier=100,
        currency="USD",
        executed_at=datetime(2026, 8, day, 14, tzinfo=UTC),
        open_close="C" if closing else "O",
        expiry=expiry,
        option_type=option_type,
        strike=Decimal(strike),
        deleted=False,
    )


def _trade(*, closed: bool = False, is_combo: bool = True) -> Trade:
    return Trade(is_combo=is_combo, closed_at=datetime(2026, 8, 20, tzinfo=UTC) if closed else None)


def _net(legs: list[LogicalExecution], *, closed: bool = False) -> tuple[int | None, str | None, str | None]:
    """Return units and both prices as the API shows them."""
    result = combo_net_prices(_trade(closed=closed), legs)
    return result.units, *(None if price is None else str(price) for price in (result.entry, result.exit))


def _credit_spread() -> list[LogicalExecution]:
    return [
        _leg("675", SHORT, "1", "2.02"),
        _leg("670", LONG, "1", "1.35"),
        _leg("675", LONG, "1", "2.10", day=2, closing=True),
        _leg("670", SHORT, "1", "1.37", day=2, closing=True),
    ]


def test_credit_spread_closed_with_a_debit() -> None:
    assert _net(_credit_spread(), closed=True) == (1, "0.67", "-0.73")


def test_debit_spread_closed_with_a_credit() -> None:
    legs = [
        _leg("500", LONG, "1", "9.56"),
        _leg("510", SHORT, "1", "5.00"),
        _leg("500", SHORT, "1", "6.61", day=2, closing=True),
        _leg("510", LONG, "1", "4.00", day=2, closing=True),
    ]
    assert _net(legs, closed=True) == (1, "-4.56", "2.61")


def test_expired_spread_has_exit_price_zero() -> None:
    legs = [
        _leg("690", SHORT, "1", "3.00"),
        _leg("685", LONG, "1", "1.10"),
        _leg("690", LONG, "1", "0", day=2, closing=True),
        _leg("685", SHORT, "1", "0", day=2, closing=True),
    ]
    assert _net(legs, closed=True) == (1, "1.9", "0")


def test_spreads_opened_in_two_orders_show_the_average() -> None:
    legs = [
        _leg("690", SHORT, "1", "3.00"),
        _leg("685", LONG, "1", "1.40"),
        _leg("690", SHORT, "1", "3.10", day=2),
        _leg("685", LONG, "1", "1.47", day=2),
        _leg("690", LONG, "2", "0.80", day=3, closing=True),
        _leg("685", SHORT, "2", "0.30", day=3, closing=True),
    ]
    assert _net(legs, closed=True) == (2, "1.615", "-0.5")


def test_butterfly() -> None:
    legs = [_leg("100", LONG, "1", "5.00"), _leg("105", SHORT, "2", "3.00"), _leg("110", LONG, "1", "1.60")]
    assert _net(legs) == (1, "-0.6", None)


def test_iron_condor_closed_as_two_verticals() -> None:
    opening = [
        _leg("480", LONG, "1", "0.50"),
        _leg("490", SHORT, "1", "1.20"),
        _leg("510", SHORT, "1", "1.30", option_type="C"),
        _leg("520", LONG, "1", "0.50", option_type="C"),
    ]
    put_side = [_leg("490", LONG, "1", "0.30", day=2, closing=True), _leg("480", SHORT, "1", "0.10", day=2, closing=True)]
    call_side = [
        _leg("510", LONG, "1", "0.60", day=3, closing=True, option_type="C"),
        _leg("520", SHORT, "1", "0.20", day=3, closing=True, option_type="C"),
    ]
    assert _net([*opening, *put_side]) == (1, "1.5", None)
    assert _net([*opening, *put_side, *call_side], closed=True) == (1, "1.5", "-0.6")


def test_leg_added_later_counts_towards_units_and_entry() -> None:
    legs = [_leg("675", SHORT, "2", "2.02"), _leg("670", LONG, "2", "1.35"), _leg("660", LONG, "1", "0.50", day=2)]
    assert _net(legs) == (1, "0.84", None)


def test_divided_execution_counts_as_fully_closed() -> None:
    legs = [
        _leg("675", SHORT, "1", "2.00"),
        _leg("670", LONG, "1", "1.00"),
        *[_leg("675", LONG, "0.33333333", "1.50", day=2, closing=True) for _ in range(3)],
        _leg("670", SHORT, "1", "0.50", day=2, closing=True),
    ]
    assert _net(legs, closed=True) == (1, "1", "-1")


def test_price_that_does_not_divide_evenly_is_rounded_to_eight_decimals() -> None:
    legs = [_leg("675", SHORT, "2", "1.00"), _leg("675", SHORT, "1", "2.00"), _leg("670", LONG, "3", "1.00")]
    assert _net(legs) == (3, "0.33333333", None)


def test_ratio_spread() -> None:
    assert _net([_leg("500", LONG, "1", "3.00"), _leg("510", SHORT, "2", "1.00")]) == (1, "-1", None)


def test_strangle() -> None:
    assert _net([_leg("480", SHORT, "3", "1.20"), _leg("520", SHORT, "3", "0.90", option_type="C")]) == (3, "2.1", None)


def test_calendar_with_two_expiries() -> None:
    legs = [_leg("500", SHORT, "1", "2.00"), _leg("500", LONG, "1", "3.25", expiry=date(2027, 1, 15))]
    assert _net(legs) == (1, "-1.25", None)


def test_uneven_scaling_uses_the_greatest_common_divisor() -> None:
    assert _net([_leg("675", SHORT, "3", "2.00"), _leg("670", LONG, "2", "1.00")]) == (1, "4", None)


def test_contract_closed_and_opened_again_counts_twice() -> None:
    legs = _credit_spread() + [
        _leg("675", SHORT, "1", "3.02", day=3),
        _leg("670", LONG, "1", "1.35", day=3),
        _leg("675", LONG, "1", "0", day=4, closing=True),
        _leg("670", SHORT, "1", "0", day=4, closing=True),
    ]
    assert _net(legs, closed=True) == (2, "1.17", "-0.365")


@pytest.mark.parametrize("closed_legs", [0, 1])
def test_open_spread_has_no_exit_price(closed_legs: int) -> None:
    assert _net(_credit_spread()[: 2 + closed_legs]) == (1, "0.67", None)


@pytest.mark.parametrize("quantity", ["1", "3"])
def test_closing_date_with_different_closed_quantity_has_no_exit_price(quantity: str) -> None:
    legs = [
        _leg("675", SHORT, "2", "2.02"),
        _leg("670", LONG, "2", "1.35"),
        _leg("675", LONG, quantity, "2.10", day=2, closing=True),
        _leg("670", SHORT, quantity, "1.37", day=2, closing=True),
    ]
    assert _net(legs, closed=True) == (2, "0.67", None)


def test_single_trade_is_empty() -> None:
    assert combo_net_prices(_trade(is_combo=False), _credit_spread()) == EMPTY


def test_deleted_legs_do_not_count() -> None:
    legs = [*_credit_spread()[:2], _leg("660", LONG, "1", "9.00")]
    legs[2].deleted = True
    assert _net(legs) == (1, "0.67", None)

    for leg in legs:
        leg.deleted = True
    assert combo_net_prices(_trade(), legs) == EMPTY


def test_trade_without_legs_is_empty() -> None:
    assert combo_net_prices(_trade(closed=True), []) == EMPTY


def test_covered_call_is_empty() -> None:
    shares = _leg("0", LONG, "100", "150")
    shares.asset_class = AssetClass.EQUITY
    shares.multiplier = 1
    assert combo_net_prices(_trade(), [shares, _leg("150", SHORT, "1", "5.00", option_type="C")]) == EMPTY


def test_option_leg_without_contract_details_is_empty() -> None:
    manual = _leg("670", LONG, "1", "1.35")
    manual.conid = manual.strike = manual.expiry = None
    assert combo_net_prices(_trade(), [_credit_spread()[0], manual]) == EMPTY


def test_closing_leg_without_its_opening_is_empty() -> None:
    assert combo_net_prices(_trade(closed=True), _credit_spread()[1:]) == EMPTY


def test_closing_leg_on_the_opening_side_is_empty() -> None:
    """A credit and a debit spread on the same contracts, merged into one trade: the second close is no entry."""
    legs = [
        _leg("675", SHORT, "1", "2.00"),
        _leg("670", LONG, "1", "1.00"),
        _leg("675", LONG, "1", "1.50", day=2, closing=True),
        _leg("670", SHORT, "1", "0.50", day=2, closing=True),
        _leg("675", LONG, "1", "3.00", day=3),
        _leg("670", SHORT, "1", "1.00", day=3),
        _leg("675", SHORT, "1", "4.00", day=4, closing=True),
        _leg("670", LONG, "1", "0.20", day=4, closing=True),
    ]
    assert combo_net_prices(_trade(closed=True), legs) == EMPTY


def test_equal_totals_with_different_quantities_per_contract_have_no_exit_price() -> None:
    legs = [_leg("675", SHORT, "1", "2.02"), _leg("670", LONG, "1", "1.35"), _leg("675", LONG, "2", "2.10", day=2, closing=True)]
    assert _net(legs, closed=True) == (1, "0.67", None)


@pytest.mark.parametrize("field,value", [("multiplier", 10), ("currency", "EUR"), ("currency", None), ("quantity", Decimal("0.5"))])
def test_legs_that_do_not_fit_together_are_empty(field: str, value: object) -> None:
    legs = _credit_spread()[:2]
    setattr(legs[1], field, value)
    assert combo_net_prices(_trade(), legs) == EMPTY


@pytest.mark.parametrize("seed", range(60))
def test_net_prices_explain_the_gross_pnl(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 - reproducible test data
    units = rng.randint(1, 5)
    legs: list[LogicalExecution] = []
    for index in range(rng.randint(2, 4)):
        strike, side, ratio = str(500 + 5 * index), rng.choice([LONG, SHORT]), rng.randint(1, 3)
        for _ in range(units):
            legs.append(_leg(strike, side, str(ratio), str(Decimal(rng.randint(1, 2000)) / 100), day=rng.randint(1, 5)))
        other = SHORT if side == LONG else LONG
        legs.append(_leg(strike, other, str(ratio * units), str(Decimal(rng.randint(0, 2000)) / 100), day=9, closing=True))

    result = combo_net_prices(_trade(closed=True), legs)
    pnl = trade_combo_gross_pnl(legs)

    assert result.units is not None and result.units % units == 0
    assert result.entry is not None and result.exit is not None and pnl is not None
    rounding = Decimal("0.00000001") * result.units * 100
    assert abs((result.entry + result.exit) * result.units * 100 - pnl) <= rounding
