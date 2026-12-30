"""recalculate combo results from leg prices and correct commission credits

Revision ID: a7d2f09c5e31
Revises: c3d85a1f7e42
Create Date: 2026-12-30 11:30:00.000000

"""

import logging
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d2f09c5e31"
down_revision: str | None = "c3d85a1f7e42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Data-only, idempotent correction of stored results (OpenSpec change
# close-combo-legs-individually, D8 to D10). Until now the P&L of a combo was the
# sum of the broker values, which already contain the commission, and a commission
# credit was stored as a cost. An import never rebuilds a closed documented trade,
# so the stored values are corrected here. The calculation is deliberately a copy
# of the application code: a migration must not change when that code does.

_QUANTITY_DECIMALS = 6
_STORED_DECIMALS = 8

_CREDIT_CANDIDATES_SQL = """
    SELECT id, commission, raw_data->>'ibCommission' AS ib_commission, raw_data->>'commission' AS other_commission
    FROM broker_raw_transactions
    WHERE user_id = :user_id AND lower(broker_type) = 'ibkr' AND commission > 0
"""

# A divided execution keeps the broker id only on its root, and the next import
# restores deleted originals. Both are therefore included.
_CREDIT_EXECUTIONS_SQL = """
    WITH RECURSIVE family AS (
        SELECT id FROM logical_executions
        WHERE user_id = :user_id AND origin = 'imported' AND source_id = :raw_id
        UNION
        SELECT child.id FROM logical_executions child JOIN family ON child.parent_id = family.id
        WHERE child.user_id = :user_id
    )
    SELECT le.id, le.trade_id, le.commission, le.deleted
    FROM logical_executions le JOIN family USING (id)
    WHERE le.user_modified = false AND le.commission > 0
"""

_COMBO_LEGS_SQL = """
    SELECT le.trade_id, le.conid, le.symbol, le.expiry, le.option_type, le.strike, le.direction::text AS direction,
           le.quantity, le.price, le.multiplier, le.commission, le.open_close
    FROM logical_executions le JOIN trades t ON t.id = le.trade_id
    WHERE t.user_id = :user_id AND t.is_combo AND t.closed_at IS NOT NULL AND le.deleted = false
    ORDER BY le.executed_at, (le.open_close = 'C') IS TRUE, le.source_id IS NULL, le.source_id, le.id
"""

_CLOSED_COMBOS_SQL = """
    SELECT t.id, t.symbol, t.commission, t.pnl, t.net_pnl,
           EXISTS (
               SELECT 1 FROM corporate_actions ca
               WHERE ca.user_id = t.user_id AND ca.symbol = t.symbol
                 AND ca.date BETWEEN t.opened_at::date AND t.closed_at::date
           ) AS has_corporate_action
    FROM trades t
    WHERE t.user_id = :user_id AND t.is_combo AND t.closed_at IS NOT NULL
    ORDER BY t.id
"""


def _number(value: str | None) -> Decimal:
    try:
        number = Decimal((value or "").strip())
    except InvalidOperation:
        return Decimal(0)
    return number if number.is_finite() else Decimal(0)


def _contract_keys(legs: Sequence[Any]) -> list[str | None]:
    """Return ``conid``, else the option terms, else ``None`` for each leg."""

    def terms(leg: Any) -> str | None:
        if leg.expiry is None or not leg.option_type or leg.strike is None:
            return None
        return f"{leg.symbol} {leg.expiry.isoformat()} {leg.option_type} {leg.strike.normalize():f}"

    conid_by_terms = {key: leg.conid for leg in reversed(legs) if leg.conid and (key := terms(leg))}
    return [leg.conid or (conid_by_terms.get(key, key) if (key := terms(leg)) else None) for leg in legs]


def _gross_pnl(legs: Sequence[Any]) -> Decimal | str:
    """Return the gross result of a flat combo, or the reason why it has none."""
    if not legs:
        return "no_legs"
    by_contract: dict[str, list[Any]] = defaultdict(list)
    for leg, key in zip(legs, _contract_keys(legs), strict=True):
        if key is None:
            return "leg_without_contract"
        by_contract[key].append(leg)

    total = Decimal(0)
    for contract_legs in by_contract.values():
        signed = [(leg.quantity if leg.direction == "LONG" else -leg.quantity, leg.price * leg.multiplier) for leg in contract_legs]
        if round(sum((quantity for quantity, _ in signed), Decimal(0)), _QUANTITY_DECIMALS) != 0:
            return "not_flat"
        if all(leg.open_close == "C" for leg in contract_legs):
            return "no_opening_leg"
        # Shares of a divided execution are rounded. Averages keep the rest from being priced.
        bought = sum((quantity for quantity, _ in signed if quantity > 0), Decimal(0))
        sold = -sum((quantity for quantity, _ in signed if quantity < 0), Decimal(0))
        cost = sum((quantity * value for quantity, value in signed if quantity > 0), Decimal(0))
        proceeds = -sum((quantity * value for quantity, value in signed if quantity < 0), Decimal(0))
        total += round(min(bought, sold), _QUANTITY_DECIMALS) * (proceeds / sold - cost / bought)
    return round(total, _STORED_DECIMALS)


def _correct_credits(conn: sa.Connection, user_id: Any) -> dict[Any, Decimal]:
    """Give commission credits their negative sign and return the change per trade."""
    change_by_trade: dict[Any, Decimal] = defaultdict(Decimal)
    for raw in conn.execute(sa.text(_CREDIT_CANDIDATES_SQL), {"user_id": user_id}).fetchall():
        # IBKR reports a charge as negative and a credit as positive.
        if max(_number(raw.ib_commission), _number(raw.other_commission), key=abs) <= 0:
            continue
        for execution in conn.execute(sa.text(_CREDIT_EXECUTIONS_SQL), {"user_id": user_id, "raw_id": raw.id}).fetchall():
            conn.execute(sa.text("UPDATE logical_executions SET commission = -commission WHERE id = :id"), {"id": execution.id})
            if execution.trade_id is not None and not execution.deleted:
                change_by_trade[execution.trade_id] -= 2 * execution.commission
        conn.execute(sa.text("UPDATE broker_raw_transactions SET commission = -commission WHERE id = :id"), {"id": raw.id})
        logger.info("commission_credit_corrected raw_id=%s", raw.id)
    return change_by_trade


def _recalculate_combos(conn: sa.Connection, user_id: Any) -> tuple[set[Any], int]:
    """Recalculate the closed combos of one user and return those that have a result, and the number changed."""
    legs_by_trade: dict[Any, list[Any]] = defaultdict(list)
    for leg in conn.execute(sa.text(_COMBO_LEGS_SQL), {"user_id": user_id}):
        legs_by_trade[leg.trade_id].append(leg)

    recalculated: set[Any] = set()
    changed = 0
    for trade in conn.execute(sa.text(_CLOSED_COMBOS_SQL), {"user_id": user_id}).fetchall():
        legs = legs_by_trade[trade.id]
        pnl = "corporate_action" if trade.has_corporate_action else _gross_pnl(legs)
        if isinstance(pnl, str):
            logger.warning("combo_recalculation_skipped trade_id=%s symbol=%s reason=%s", trade.id, trade.symbol, pnl)
            continue
        recalculated.add(trade.id)
        commission = sum((leg.commission for leg in legs), Decimal(0))
        if (trade.commission, trade.pnl, trade.net_pnl) == (commission, pnl, pnl - commission):
            continue
        conn.execute(
            sa.text("UPDATE trades SET commission = :commission, pnl = :pnl, net_pnl = :net_pnl WHERE id = :id"),
            {"commission": commission, "pnl": pnl, "net_pnl": pnl - commission, "id": trade.id},
        )
        changed += 1
        logger.info("combo_recalculated trade_id=%s symbol=%s", trade.id, trade.symbol)
    return recalculated, changed


def upgrade() -> None:
    conn = op.get_bind()
    changed = 0
    for user_id in conn.execute(sa.text("SELECT id FROM users ORDER BY id")).scalars().all():
        # Row level security hides all rows from a role without BYPASSRLS unless the user is set.
        conn.execute(sa.text("SELECT set_config('app.current_user_id', :user_id, true)"), {"user_id": str(user_id)})
        change_by_trade = _correct_credits(conn, user_id)
        recalculated, changed_combos = _recalculate_combos(conn, user_id)
        changed += changed_combos
        for trade_id, change in change_by_trade.items():
            if trade_id not in recalculated:
                conn.execute(
                    sa.text("UPDATE trades SET commission = commission + :change, net_pnl = net_pnl - :change WHERE id = :id"),
                    {"change": change, "id": trade_id},
                )
    logger.info("combo_recalculation_migration changed=%d", changed)


def downgrade() -> None:
    # No-op by design: the previous values were wrong. They only come back from a backup.
    logger.info("combo_recalculation_migration downgrade is a no-op")
