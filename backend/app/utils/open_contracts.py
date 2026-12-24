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
from typing import TYPE_CHECKING

from app.models.trade import AssetClass, Direction

if TYPE_CHECKING:
    from app.models.logical_execution import LogicalExecution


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


def has_open_contract(legs: Sequence[LogicalExecution]) -> bool:
    """Whether a spread still holds a contract. Legs that cannot be assigned count as open."""
    try:
        return any(position.open_quantity > 0 for position in contract_positions(legs).values())
    except ValueError:
        return True


def _option_terms(leg: LogicalExecution) -> str | None:
    if leg.expiry is None or not leg.option_type or leg.strike is None:
        return None
    return f"{leg.symbol} {leg.expiry.isoformat()} {leg.option_type} {leg.strike.normalize():f}"


def _total(legs: Sequence[LogicalExecution]) -> Decimal:
    return sum((leg.quantity for leg in legs), Decimal(0))
