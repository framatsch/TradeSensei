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

"""Integration test for the migration backfill that protects documented trades."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountType
from app.models.annotation_definition import AnnotationDefinition
from app.models.playbook import Playbook
from app.models.portfolio import Portfolio
from app.models.taxonomy import Taxonomy
from app.models.trade import AssetClass, Direction, Trade
from app.models.trade_annotation import TradeAnnotation
from app.models.trade_note import TradeNote
from app.models.trade_taxonomy import TradeTaxonomy
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def _load_backfill_sql() -> str:
    versions_dir = Path(__file__).resolve().parents[2] / "alembic" / "versions"
    matches = sorted(versions_dir.glob("*add_broker_import_runs_and_protect*.py"))
    assert len(matches) == 1, f"Expected one migration file, got {matches}"
    spec = importlib.util.spec_from_file_location("protect_documented_migration", matches[0])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sql = module.BACKFILL_PROTECTED_TRADES_SQL
    assert isinstance(sql, str)
    return sql


def _new_trade(
    user_id: uuid.UUID,
    account_id: uuid.UUID,
    symbol: str,
    **overrides: object,
) -> Trade:
    return Trade(
        user_id=user_id,
        account_id=account_id,
        symbol=symbol,
        direction=Direction.LONG,
        asset_class=AssetClass.EQUITY,
        quantity=Decimal("1"),
        entry_price=Decimal("100"),
        opened_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        currency="USD",
        is_manually_edited=False,
        **overrides,  # type: ignore[arg-type]
    )


async def test_migration_marks_only_documented_trades_as_protected(db_session: AsyncSession) -> None:
    suffix = uuid.uuid4().hex[:8]
    user = User(username=f"mig_{suffix}", email=f"mig_{suffix}@example.com", hashed_password="not-used-in-test")
    db_session.add(user)
    await db_session.flush()
    await db_session.execute(text(f"SET LOCAL app.current_user_id = '{user.id}'"))  # noqa: S608

    portfolio = Portfolio(user_id=user.id, name="Migration Portfolio", base_currency="USD")
    db_session.add(portfolio)
    await db_session.flush()

    account = Account(user_id=user.id, portfolio_id=portfolio.id, name="Migration IBKR", type=AccountType.IBKR, currency="USD")
    playbook = Playbook(user_id=user.id, name=f"PB-{suffix}")
    taxonomy = Taxonomy(user_id=user.id, name=f"tax-{suffix}", scope="trades", color_hex="#10B981")
    ann_def = AnnotationDefinition(user_id=user.id, name=f"ann-{suffix}", type="int", scope="trades")
    db_session.add_all([account, playbook, taxonomy, ann_def])
    await db_session.flush()

    t_journal = _new_trade(user.id, account.id, "JRNL", journal="Reviewed trade")
    t_playbook = _new_trade(user.id, account.id, "PLBK", playbook_id=playbook.id)
    t_image = _new_trade(user.id, account.id, "IMGS", image_urls=[f"tradesensei/trades/{user.id}/chart.png"])
    t_tax = _new_trade(user.id, account.id, "TAGS")
    t_ann = _new_trade(user.id, account.id, "ANNS")
    t_note = _new_trade(user.id, account.id, "NOTE")
    t_rating = _new_trade(user.id, account.id, "RATE", user_rating=4)
    t_link = _new_trade(user.id, account.id, "LINK", tradingview_link="https://www.tradingview.com/x/test/")
    t_plain = _new_trade(user.id, account.id, "PLIN", journal="   ", image_urls=[])

    db_session.add_all([t_journal, t_playbook, t_image, t_tax, t_ann, t_note, t_rating, t_link, t_plain])
    await db_session.flush()

    db_session.add(TradeTaxonomy(trade_id=t_tax.id, taxonomy_id=taxonomy.id))
    db_session.add(TradeAnnotation(trade_id=t_ann.id, annotation_definition_id=ann_def.id, value_int=3))
    db_session.add(TradeNote(trade_id=t_note.id, user_id=user.id, content="Post-trade note"))
    await db_session.flush()

    expected_protected = {t_journal.id, t_playbook.id, t_image.id, t_tax.id, t_ann.id, t_note.id, t_rating.id, t_link.id}
    plain_id = t_plain.id

    await db_session.execute(text(_load_backfill_sql()))
    db_session.expire_all()

    rows = (await db_session.execute(select(Trade.id, Trade.is_manually_edited).where(Trade.id.in_(expected_protected | {plain_id})))).all()
    flags = {row[0]: row[1] for row in rows}
    for trade_id in expected_protected:
        assert flags[trade_id] is True, f"Expected trade {trade_id} to be protected"
    assert flags[plain_id] is False
