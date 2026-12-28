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

"""Integration tests verifying every metadata writer protects trades on re-import."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mcp import _handle_link_trade_playbook, _handle_sync_trade_metadata
from app.models.account import Account, AccountType
from app.models.annotation_definition import AnnotationDefinition
from app.models.playbook import Playbook
from app.models.portfolio import Portfolio
from app.models.taxonomy import Taxonomy
from app.models.trade import AssetClass, Direction, Trade
from app.models.trade_annotation import TradeAnnotation
from app.models.trade_taxonomy import TradeTaxonomy
from app.models.user import User
from app.schemas.trade import BulkTaxonomyMode, TradeUpdate
from app.services.brokers.contracts import BrokerType
from app.services.import_service import ImportService
from app.services.trade_service import TradeService

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_INITIAL_CLOSED_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="MetaProtectInit" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U2222222" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U2222222" assetCategory="STK" symbol="NVDA" conid="4815747"
               tradeDate="20260610" dateTime="20260610;100000"
               quantity="10" tradePrice="100.00" ibCommission="-1.00"
               fifoPnlRealized="0" openCloseIndicator="O"
               buySell="BUY" transactionID="9100001" multiplier="1" currency="USD" />
        <Trade accountId="U2222222" assetCategory="STK" symbol="NVDA" conid="4815747"
               tradeDate="20260611" dateTime="20260611;150000"
               quantity="-10" tradePrice="110.00" ibCommission="-1.00"
               fifoPnlRealized="98.00" openCloseIndicator="C"
               buySell="SELL" transactionID="9100002" multiplier="1" currency="USD" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""

_WITH_EARLIER_EXEC_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="MetaProtectRebuild" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U2222222" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U2222222" assetCategory="STK" symbol="NVDA" conid="4815747"
               tradeDate="20260605" dateTime="20260605;093000"
               quantity="10" tradePrice="95.00" ibCommission="-1.00"
               fifoPnlRealized="0" openCloseIndicator="O"
               buySell="BUY" transactionID="9100000" multiplier="1" currency="USD" />
        <Trade accountId="U2222222" assetCategory="STK" symbol="NVDA" conid="4815747"
               tradeDate="20260610" dateTime="20260610;100000"
               quantity="10" tradePrice="100.00" ibCommission="-1.00"
               fifoPnlRealized="0" openCloseIndicator="O"
               buySell="BUY" transactionID="9100001" multiplier="1" currency="USD" />
        <Trade accountId="U2222222" assetCategory="STK" symbol="NVDA" conid="4815747"
               tradeDate="20260611" dateTime="20260611;150000"
               quantity="-10" tradePrice="110.00" ibCommission="-1.00"
               fifoPnlRealized="98.00" openCloseIndicator="C"
               buySell="SELL" transactionID="9100002" multiplier="1" currency="USD" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""


async def _setup_context(session: AsyncSession) -> tuple[User, Portfolio, Account, Taxonomy, AnnotationDefinition]:
    suffix = uuid.uuid4().hex[:8]
    user = User(
        username=f"mp_{suffix}",
        email=f"mp_{suffix}@example.com",
        hashed_password="not-used-in-test",
    )
    session.add(user)
    await session.flush()
    await session.execute(text(f"SET LOCAL app.current_user_id = '{user.id}'"))  # noqa: S608
    portfolio = Portfolio(user_id=user.id, name="Protect Portfolio", base_currency="USD")
    session.add(portfolio)
    await session.flush()
    account = Account(
        user_id=user.id,
        portfolio_id=portfolio.id,
        name="Protect IBKR",
        type=AccountType.IBKR,
        currency="USD",
    )
    taxonomy = Taxonomy(user_id=user.id, name=f"setup-{suffix}", scope="trades", color_hex="#10B981")
    ann_def = AnnotationDefinition(user_id=user.id, name=f"conviction-{suffix}", type="int", scope="trades")
    session.add_all([account, taxonomy, ann_def])
    await session.flush()
    return user, portfolio, account, taxonomy, ann_def


async def _import_initial_closed_trade(session: AsyncSession, portfolio_id: uuid.UUID, account_id: uuid.UUID, user_id: uuid.UUID) -> Trade:
    await ImportService(session).import_trades(
        content=_INITIAL_CLOSED_XML,
        filename="init.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio_id,
        account_id=account_id,
        user_id=user_id,
    )
    trades = list((await session.execute(select(Trade).where(Trade.account_id == account_id))).scalars().all())
    assert len(trades) == 1
    assert trades[0].is_manually_edited is False
    return trades[0]


async def test_mcp_sync_trade_metadata_protects_trade_on_reimport(db_session: AsyncSession) -> None:
    user, portfolio, account, taxonomy, ann_def = await _setup_context(db_session)
    trade = await _import_initial_closed_trade(db_session, portfolio.id, account.id, user.id)
    original_id = trade.id
    taxonomy_id = taxonomy.id

    await _handle_sync_trade_metadata(
        user.id,
        db_session,
        {
            "trade_ids": [str(original_id)],
            "journal": "MCP documented thesis",
            "taxonomy_ids": [str(taxonomy_id)],
            "annotations": [{"annotation_definition_id": str(ann_def.id), "value": 4}],
        },
    )

    await ImportService(db_session).import_trades(
        content=_WITH_EARLIER_EXEC_XML,
        filename="rebuild.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
        overwrite_manually_edited=False,
    )

    db_session.expire_all()
    kept = await db_session.scalar(select(Trade).where(Trade.id == original_id))
    assert kept is not None
    assert kept.is_manually_edited is True
    assert kept.journal == "MCP documented thesis"

    tag_ids = list((await db_session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == original_id))).scalars().all())
    assert tag_ids == [taxonomy_id]

    ann_values = list((await db_session.execute(select(TradeAnnotation.value_int).where(TradeAnnotation.trade_id == original_id))).scalars().all())
    assert ann_values == [4]


async def test_bulk_assign_taxonomies_protects_trade_on_reimport(db_session: AsyncSession) -> None:
    user, portfolio, account, taxonomy, _ = await _setup_context(db_session)
    trade = await _import_initial_closed_trade(db_session, portfolio.id, account.id, user.id)
    original_id = trade.id
    taxonomy_id = taxonomy.id

    updated = await TradeService(db_session).bulk_assign_taxonomies(
        trade_ids=[original_id],
        taxonomy_ids=[taxonomy_id],
        mode=BulkTaxonomyMode.add,
        user_id=user.id,
        portfolio_id=portfolio.id,
    )
    assert updated == 1

    await ImportService(db_session).import_trades(
        content=_WITH_EARLIER_EXEC_XML,
        filename="rebuild.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
        overwrite_manually_edited=False,
    )

    db_session.expire_all()
    kept = await db_session.scalar(select(Trade).where(Trade.id == original_id))
    assert kept is not None
    assert kept.is_manually_edited is True
    tag_ids = list((await db_session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == original_id))).scalars().all())
    assert tag_ids == [taxonomy_id]


async def test_tag_only_trade_update_protects_trade_on_reimport(db_session: AsyncSession) -> None:
    user, portfolio, account, taxonomy, _ = await _setup_context(db_session)
    trade = await _import_initial_closed_trade(db_session, portfolio.id, account.id, user.id)
    original_id = trade.id
    taxonomy_id = taxonomy.id

    await TradeService(db_session).update_trade(
        trade_id=original_id,
        data=TradeUpdate(taxonomy_ids=[taxonomy_id]),
        user_id=user.id,
        portfolio_id=portfolio.id,
    )

    await ImportService(db_session).import_trades(
        content=_WITH_EARLIER_EXEC_XML,
        filename="rebuild.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
        overwrite_manually_edited=False,
    )

    db_session.expire_all()
    kept = await db_session.scalar(select(Trade).where(Trade.id == original_id))
    assert kept is not None
    assert kept.is_manually_edited is True
    tag_ids = list((await db_session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == original_id))).scalars().all())
    assert tag_ids == [taxonomy_id]


async def test_metadata_propagation_protects_sibling_trade_on_reimport(db_session: AsyncSession) -> None:
    user, portfolio, account, taxonomy, _ = await _setup_context(db_session)
    shared_position_id = uuid.uuid4()
    older_time = datetime(2026, 6, 10, 10, 0, tzinfo=UTC)

    source = Trade(
        user_id=user.id,
        account_id=account.id,
        position_id=shared_position_id,
        symbol="NVDA",
        broker_conid="4815747",
        direction=Direction.LONG,
        asset_class=AssetClass.EQUITY,
        quantity=Decimal("10"),
        entry_price=Decimal("100"),
        opened_at=older_time,
        currency="USD",
        is_manually_edited=False,
        updated_at=older_time + timedelta(minutes=5),
    )
    sibling = Trade(
        user_id=user.id,
        account_id=account.id,
        position_id=shared_position_id,
        symbol="AMD",
        broker_conid="4391",
        direction=Direction.LONG,
        asset_class=AssetClass.EQUITY,
        quantity=Decimal("5"),
        entry_price=Decimal("150"),
        opened_at=older_time,
        currency="USD",
        is_manually_edited=False,
        updated_at=older_time,
    )
    db_session.add_all([source, sibling])
    await db_session.flush()
    user_id = user.id
    portfolio_id = portfolio.id
    account_id = account.id
    source_id = source.id
    sibling_id = sibling.id
    taxonomy_id = taxonomy.id

    # Scalar propagation (journal)
    await TradeService(db_session).update_trade(
        trade_id=source_id,
        data=TradeUpdate(journal="Shared position note"),
        user_id=user_id,
        portfolio_id=portfolio_id,
    )
    db_session.expire_all()
    after_scalar = await db_session.scalar(select(Trade).where(Trade.id == sibling_id))
    assert after_scalar is not None
    assert after_scalar.journal == "Shared position note"
    assert after_scalar.is_manually_edited is True

    # Taxonomy-only propagation on a fresh unprotected sibling
    sibling_tax = Trade(
        user_id=user_id,
        account_id=account_id,
        position_id=shared_position_id,
        symbol="AVGO",
        broker_conid="4392",
        direction=Direction.LONG,
        asset_class=AssetClass.EQUITY,
        quantity=Decimal("2"),
        entry_price=Decimal("200"),
        opened_at=older_time,
        currency="USD",
        is_manually_edited=False,
        updated_at=older_time,
    )
    db_session.add(sibling_tax)
    await db_session.flush()
    sibling_tax_id = sibling_tax.id

    await TradeService(db_session).update_trade(
        trade_id=source_id,
        data=TradeUpdate(taxonomy_ids=[taxonomy_id]),
        user_id=user_id,
        portfolio_id=portfolio_id,
    )
    db_session.expire_all()
    after_tax = await db_session.scalar(select(Trade).where(Trade.id == sibling_tax_id))
    assert after_tax is not None
    assert after_tax.is_manually_edited is True

    # Re-import without override must preserve both protected siblings and their IDs/metadata.
    await ImportService(db_session).import_trades(
        content=_WITH_EARLIER_EXEC_XML,
        filename="rebuild.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio_id,
        account_id=account_id,
        user_id=user_id,
        overwrite_manually_edited=False,
    )
    db_session.expire_all()
    kept_scalar = await db_session.scalar(select(Trade).where(Trade.id == sibling_id))
    kept_tax = await db_session.scalar(select(Trade).where(Trade.id == sibling_tax_id))
    assert kept_scalar is not None and kept_scalar.journal == "Shared position note"
    assert kept_tax is not None
    tax_ids = list((await db_session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == sibling_tax_id))).scalars().all())
    assert tax_ids == [taxonomy_id]


async def test_mcp_link_trade_playbook_protects_trade_on_reimport(db_session: AsyncSession) -> None:
    user, portfolio, account, _, _ = await _setup_context(db_session)
    trade = await _import_initial_closed_trade(db_session, portfolio.id, account.id, user.id)
    original_id = trade.id
    playbook = Playbook(user_id=user.id, name=f"PB-{uuid.uuid4().hex[:8]}")
    db_session.add(playbook)
    await db_session.flush()
    playbook_id = playbook.id

    await _handle_link_trade_playbook(user.id, db_session, {"trade_id": str(original_id), "playbook_id": str(playbook_id)})
    await ImportService(db_session).import_trades(
        content=_WITH_EARLIER_EXEC_XML,
        filename="rebuild.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
        overwrite_manually_edited=False,
    )

    db_session.expire_all()
    kept = await db_session.scalar(select(Trade).where(Trade.id == original_id))
    assert kept is not None
    assert kept.playbook_id == playbook_id
