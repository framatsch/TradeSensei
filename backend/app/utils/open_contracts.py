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

"""Open quantity and entry price per contract, computed from the legs of one trade."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from math import gcd
from typing import TYPE_CHECKING

from app.models.logical_execution import EXECUTION_ORIGIN_MANUAL
from app.models.trade import AssetClass, Direction

if TYPE_CHECKING:
    from app.models.logical_execution import LogicalExecution
    from app.models.trade import Trade

# Shares of a divided execution are stored with eight decimals, so three thirds
# add up to 0.99999999. Quantities are therefore compared after rounding.
_QUANTITY_DECIMALS = 6
_PNL_DECIMALS = 10
# Precision of a stored leg price.
_PRICE_DECIMALS = 8


@dataclass(frozen=True)
class PricedLeg:
    """The part of a combo leg that its P&L depends on.

    Attributes:
        contract: Contract key, or ``None`` when the leg cannot be assigned to one.
        is_closing: Whether the broker marked the leg as closing.
        stored_pnl: Value the user stored on a manual leg without a contract.
    """

    contract: str | None
    direction: Direction
    quantity: Decimal
    price: Decimal
    multiplier: int
    is_closing: bool = False
    stored_pnl: Decimal | None = None
    is_manual: bool = False


@dataclass(frozen=True)
class ContractPosition:
    """Opening and closing legs of one contract within a trade, each in time order."""

    contract: str
    side: Direction
    opening: tuple[LogicalExecution, ...]
    closing: tuple[LogicalExecution, ...]

    @property
    def open_quantity(self) -> Decimal:
        return _total(self.opening) - _total(self.closing)

    def entry_price(self, quantity: Decimal, already_closed: Decimal) -> Decimal:
        """Average entry of ``quantity`` units after ``already_closed`` units left first-in-first-out."""
        skip = already_closed
        needed = quantity
        cost = Decimal(0)
        for leg in self.opening:
            skipped = min(skip, leg.quantity)
            skip -= skipped
            taken = min(needed, leg.quantity - skipped)
            cost += taken * leg.price
            needed -= taken
        if needed > 0 or quantity <= 0:
            raise ValueError(f"Contract {self.contract} has no {quantity} units left to close.")
        return cost / quantity

    def closing_pnl(self, price: Decimal, quantity: Decimal, already_closed: Decimal) -> Decimal:
        """Gross P&L of closing ``quantity`` units at ``price``."""
        difference = price - self.entry_price(quantity, already_closed)
        if self.side == Direction.SHORT:
            difference = -difference
        return difference * quantity * Decimal(self.opening[0].multiplier)


def leg_order(leg: LogicalExecution) -> tuple[datetime, bool, bool, str, str]:
    """Time order of legs. Fills of the same second are ordered by broker id, so that every run gives the same result."""
    return leg.executed_at, leg.open_close == "C", leg.source_id is None, leg.source_id or "", str(leg.id)


def identify_contracts(legs: Sequence[LogicalExecution]) -> list[str | None]:
    """Return the contract key of each leg: ``conid``, else symbol, expiry, type and strike, else ``None``.

    A leg without ``conid`` gets the ``conid`` of another leg with the same terms.
    """
    conid_by_terms: dict[str, str] = {}
    for leg in legs:
        terms = _option_terms(leg)
        if leg.conid and terms:
            conid_by_terms.setdefault(terms, leg.conid)
    keys: list[str | None] = []
    for leg in legs:
        terms = _option_terms(leg)
        keys.append(leg.conid or (conid_by_terms.get(terms, terms) if terms else None))
    return keys


def contract_positions(legs: Sequence[LogicalExecution], *, single_contract_side: Direction | None = None) -> dict[str, ContractPosition]:
    """Group the legs of a trade by contract.

    Args:
        legs: Active legs of the trade.
        single_contract_side: Direction of a trade that is not a spread. All of its
            legs belong to one contract, which then needs no identification.

    Raises:
        ValueError: If a leg cannot be assigned to a contract.
    """
    keys = identify_contracts(legs)
    if single_contract_side is not None:
        distinct = {key for key in keys if key is not None}
        if len(distinct) > 1:
            raise ValueError("The trade is not a spread but holds more than one contract.")
        only_key = distinct.pop() if distinct else (legs[0].symbol if legs else "")
        keys = [only_key] * len(legs)

    grouped: dict[str, list[LogicalExecution]] = {}
    for leg, key in zip(legs, keys, strict=True):
        if key is None:
            raise ValueError(f"Leg {leg.id} cannot be assigned to a contract: it has neither a conid nor expiry, type and strike.")
        grouped.setdefault(key, []).append(leg)

    positions: dict[str, ContractPosition] = {}
    for key, contract_legs in grouped.items():
        ordered = sorted(contract_legs, key=leg_order)
        # A leg marked as closing never opens the contract, even if its time is earlier.
        first_opening = next((leg for leg in ordered if leg.open_close != "C"), ordered[0])
        side = single_contract_side or first_opening.direction
        positions[key] = ContractPosition(
            contract=key,
            side=side,
            opening=tuple(leg for leg in ordered if leg.direction == side),
            closing=tuple(leg for leg in ordered if leg.direction != side),
        )
    return positions


def match_positions(positions: dict[str, ContractPosition], legs: Sequence[LogicalExecution]) -> list[str | None]:
    """Return for each leg of another trade, or of none, the contract in ``positions`` it belongs to."""
    contracts = [position.contract for position in positions.values() for _ in (*position.opening, *position.closing)]
    own_legs = [leg for position in positions.values() for leg in (*position.opening, *position.closing)]
    keys = identify_contracts([*own_legs, *legs])
    contract_by_key = {key: contract for key, contract in zip(keys, contracts, strict=False) if key is not None}
    # Shares and the like are identified by their symbol when the trade has no better key.
    contract_by_symbol: dict[tuple[str, AssetClass], str] = {
        (leg.symbol, leg.asset_class): contract
        for leg, key, contract in zip(own_legs, keys, contracts, strict=False)
        if key is None and leg.asset_class != AssetClass.OPTION
    }
    return [
        contract_by_key.get(key) if key in contract_by_key else contract_by_symbol.get((leg.symbol, leg.asset_class))
        for leg, key in zip(legs, keys[len(own_legs) :], strict=True)
    ]


def combo_gross_pnl(legs: Sequence[PricedLeg]) -> Decimal | None:
    """Return the gross result of the closed quantity of a combo trade, calculated from the leg prices.

    Args:
        legs: Legs in time order. The oldest opening quantity is closed first.

    Returns:
        The result, or ``None`` when nothing was closed or the prices do not
        give one: an imported leg has no contract, a contract has no opening
        leg, or more was closed than opened.
    """
    by_contract: dict[str, list[PricedLeg]] = {}
    results: list[Decimal] = []
    for leg in legs:
        if leg.contract is not None:
            by_contract.setdefault(leg.contract, []).append(leg)
        elif not leg.is_manual:
            return None
        elif leg.stored_pnl is not None:
            results.append(leg.stored_pnl)

    for contract_legs in by_contract.values():
        side = next((leg.direction for leg in contract_legs if not leg.is_closing), None)
        if side is None:
            return None
        opening = [leg for leg in contract_legs if leg.direction == side]
        closing = [leg for leg in contract_legs if leg.direction != side]
        closed = round(sum((leg.quantity for leg in closing), Decimal(0)), _QUANTITY_DECIMALS)
        if closed > round(sum((leg.quantity for leg in opening), Decimal(0)), _QUANTITY_DECIMALS):
            return None
        if closed == 0:
            continue
        difference = _average_value(closing, closed) - _average_value(opening, closed)
        results.append(closed * (difference if side == Direction.LONG else -difference))

    return round(sum(results, Decimal(0)), _PNL_DECIMALS) if results else None


def _average_value(legs: Sequence[PricedLeg], quantity: Decimal) -> Decimal:
    """Average price times multiplier of the first ``quantity`` units."""
    taken = Decimal(0)
    value = Decimal(0)
    for leg in legs:
        used = min(leg.quantity, quantity - taken)
        taken += used
        value += used * leg.price * Decimal(leg.multiplier)
    return value / taken


def trade_combo_gross_pnl(legs: Sequence[LogicalExecution]) -> Decimal | None:
    """Return :func:`combo_gross_pnl` for the active legs of a stored trade."""
    ordered = sorted(legs, key=leg_order)
    return combo_gross_pnl(
        [
            PricedLeg(
                contract=contract,
                direction=leg.direction,
                quantity=leg.quantity,
                price=leg.price,
                multiplier=leg.multiplier,
                is_closing=leg.open_close == "C",
                stored_pnl=leg.pnl,
                is_manual=leg.origin == EXECUTION_ORIGIN_MANUAL,
            )
            for leg, contract in zip(ordered, identify_contracts(ordered), strict=True)
        ]
    )


@dataclass(frozen=True)
class ComboNetPrices:
    """Net prices of an option spread. All values are ``None`` when they have no clear meaning.

    Attributes:
        units: Number of spreads.
        entry: Net price per spread of the opening legs. Positive is a credit, negative a debit.
        exit: The same for the closing legs, or ``None`` while the trade is open.
    """

    units: int | None = None
    entry: Decimal | None = None
    exit: Decimal | None = None


def combo_net_prices(trade: Trade, legs: Sequence[LogicalExecution]) -> ComboNetPrices:
    """Return number, net entry price and net exit price of an option spread.

    The prices explain the gross result:
    ``(entry + exit) * units * multiplier`` equals the P&L of a closed spread.

    Args:
        trade: Trade the legs belong to.
        legs: Legs with their stored values, not split-adjusted ones. Deleted legs are ignored.
    """
    empty = ComboNetPrices()
    active = [leg for leg in legs if not leg.deleted]
    if not trade.is_combo or not active:
        return empty
    if any(leg.asset_class != AssetClass.OPTION for leg in active) or len({(leg.multiplier, leg.currency) for leg in active}) > 1:
        return empty
    try:
        positions = contract_positions(active).values()
    except ValueError:
        return empty

    opened = [round(_total(position.opening), _QUANTITY_DECIMALS) for position in positions]
    # contract_positions splits the legs by direction. A leg marked as closing can therefore land on the opening side:
    # when its contract has no opening leg, or when the trade later held the contract the other way round.
    has_closing_as_opening = any(leg.open_close == "C" for position in positions for leg in position.opening)
    if has_closing_as_opening or any(quantity <= 0 or quantity != int(quantity) for quantity in opened):
        return empty

    units = gcd(*(int(quantity) for quantity in opened))
    entry = _net_price([position.opening for position in positions], units)
    closed = [round(_total(position.closing), _QUANTITY_DECIMALS) for position in positions]
    is_closed = trade.closed_at is not None and closed == opened
    return ComboNetPrices(units, entry, _net_price([position.closing for position in positions], units) if is_closed else None)


def _net_price(legs_by_contract: Sequence[Sequence[LogicalExecution]], units: int) -> Decimal:
    """Premium received minus premium paid, per spread."""
    cash = Decimal(0)
    for legs in legs_by_contract:
        quantity = _total(legs)
        value = sum((leg.quantity * leg.price for leg in legs), Decimal(0)) * round(quantity, _QUANTITY_DECIMALS) / quantity
        cash += value if legs[0].direction == Direction.SHORT else -value
    # normalize() removes trailing zeros. Adding 0 turns its 1E+2 into 100, and -0 into 0.
    return round(cash / units, _PRICE_DECIMALS).normalize() + 0


def has_open_contract(legs: Sequence[LogicalExecution]) -> bool:
    """Whether a spread still holds a contract. Legs that cannot be assigned count as open."""
    try:
        return any(round(position.open_quantity, _QUANTITY_DECIMALS) > 0 for position in contract_positions(legs).values())
    except ValueError:
        return True


def _option_terms(leg: LogicalExecution) -> str | None:
    if leg.expiry is None or not leg.option_type or leg.strike is None:
        return None
    return f"{leg.symbol} {leg.expiry.isoformat()} {leg.option_type} {leg.strike.normalize():f}"


def _total(legs: Sequence[LogicalExecution]) -> Decimal:
    return sum((leg.quantity for leg in legs), Decimal(0))
