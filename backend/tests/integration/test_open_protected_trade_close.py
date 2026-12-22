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

"""Integration tests verifying documented open trades close with ID and metadata intact."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountType
from app.models.annotation_definition import AnnotationDefinition
from app.models.playbook import Playbook
from app.models.portfolio import Portfolio
from app.models.taxonomy import Taxonomy
from app.models.trade import Trade
from app.models.trade_annotation import TradeAnnotation
from app.models.trade_note import TradeNote
from app.models.trade_taxonomy import TradeTaxonomy
from app.models.user import User
from app.schemas.note import TradeNoteCreate
from app.schemas.trade import TradeUpdate
from app.services.brokers.contracts import BrokerType
from app.services.import_service import ImportService
from app.services.note_service import NoteService
from app.services.trade_metadata_service import TradeMetadataService
from app.services.trade_service import TradeService

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_SINGLE_OPEN_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="OpenSingle" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U3333333" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U3333333" currency="USD" assetCategory="STK" symbol="AAPL" conid="265598"
               multiplier="1" tradeDate="20260701" dateTime="20260701;093000"
               quantity="10" tradePrice="180.00" ibCommission="-1.00" netCash="-1801.00"
               openCloseIndicator="O" fifoPnlRealized="0" buySell="BUY" transactionID="9200001" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""

_SINGLE_OPEN_AND_CLOSE_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="OpenAndCloseSingle" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U3333333" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U3333333" currency="USD" assetCategory="STK" symbol="AAPL" conid="265598"
               multiplier="1" tradeDate="20260701" dateTime="20260701;093000"
               quantity="10" tradePrice="180.00" ibCommission="-1.00" netCash="-1801.00"
               openCloseIndicator="O" fifoPnlRealized="0" buySell="BUY" transactionID="9200001" />
        <Trade accountId="U3333333" currency="USD" assetCategory="STK" symbol="AAPL" conid="265598"
               multiplier="1" tradeDate="20260705" dateTime="20260705;150000"
               quantity="-10" tradePrice="190.00" ibCommission="-1.00" netCash="1899.00"
               openCloseIndicator="C" fifoPnlRealized="98.00" buySell="SELL" transactionID="9200002" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""

_PUT_SPREAD_OPEN_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="OpenPutSpread" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U3333333" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00500000"
               conid="800001" multiplier="100" tradeDate="20260801" dateTime="20260801;140000"
               quantity="-1" tradePrice="5.00" ibCommission="-0.65" netCash="499.35"
               openCloseIndicator="O" fifoPnlRealized="0" transactionID="9300001" brokerageOrderID="spy-ps-open-1" />
        <Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00495000"
               conid="800002" multiplier="100" tradeDate="20260801" dateTime="20260801;140000"
               quantity="1" tradePrice="3.00" ibCommission="-0.65" netCash="-300.65"
               openCloseIndicator="O" fifoPnlRealized="0" transactionID="9300002" brokerageOrderID="spy-ps-open-1" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""

_PUT_SPREAD_OPEN_AND_CLOSE_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="ClosePutSpread" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U3333333" fromDate="20260101" toDate="20261231" period="Annual">
      <Trades>
        <Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00500000"
               conid="800001" multiplier="100" tradeDate="20260801" dateTime="20260801;140000"
               quantity="-1" tradePrice="5.00" ibCommission="-0.65" netCash="499.35"
               openCloseIndicator="O" fifoPnlRealized="0" transactionID="9300001" brokerageOrderID="spy-ps-open-1" />
        <Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00495000"
               conid="800002" multiplier="100" tradeDate="20260801" dateTime="20260801;140000"
               quantity="1" tradePrice="3.00" ibCommission="-0.65" netCash="-300.65"
               openCloseIndicator="O" fifoPnlRealized="0" transactionID="9300002" brokerageOrderID="spy-ps-open-1" />
        <Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00500000"
               conid="800001" multiplier="100" tradeDate="20260810" dateTime="20260810;150000"
               quantity="1" tradePrice="2.00" ibCommission="-0.65" netCash="-200.65"
               openCloseIndicator="C" fifoPnlRealized="300.00" transactionID="9300003" brokerageOrderID="spy-ps-close-1" />
        <Trade accountId="U3333333" currency="USD" assetCategory="OPT" symbol="SPY   261218P00495000"
               conid="800002" multiplier="100" tradeDate="20260810" dateTime="20260810;150000"
               quantity="-1" tradePrice="1.00" ibCommission="-0.65" netCash="99.35"
               openCloseIndicator="C" fifoPnlRealized="-200.00" transactionID="9300004" brokerageOrderID="spy-ps-close-1" />
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""


async def _seed(session: AsyncSession) -> tuple[User, Portfolio, Account, Playbook, Taxonomy, AnnotationDefinition]:
    suffix = uuid.uuid4().hex[:8]
    user = User(username=f"opc_{suffix}", email=f"opc_{suffix}@example.com", hashed_password="not-used-in-test")
    session.add(user)
    await session.flush()
    await session.execute(text(f"SET LOCAL app.current_user_id = '{user.id}'"))  # noqa: S608
    portfolio = Portfolio(user_id=user.id, name="Open Close Portfolio", base_currency="USD")
    session.add(portfolio)
    await session.flush()
    account = Account(user_id=user.id, portfolio_id=portfolio.id, name="Open Close IBKR", type=AccountType.IBKR, currency="USD")
    playbook = Playbook(user_id=user.id, name=f"PB-{suffix}")
    taxonomy = Taxonomy(user_id=user.id, name=f"tag-{suffix}", scope="trades", color_hex="#10B981")
    ann_def = AnnotationDefinition(user_id=user.id, name=f"score-{suffix}", type="int", scope="trades")
    session.add_all([account, playbook, taxonomy, ann_def])
    await session.flush()
    return user, portfolio, account, playbook, taxonomy, ann_def


async def _attach_all_metadata(
    session: AsyncSession,
    *,
    trade: Trade,
    user: User,
    portfolio: Portfolio,
    playbook: Playbook,
    taxonomy: Taxonomy,
    ann_def: AnnotationDefinition,
    journal: str,
    image_ref: str,
    note_content: str,
) -> None:
    await TradeService(session).update_trade(
        trade_id=trade.id,
        data=TradeUpdate(
            journal=journal,
            playbook_id=playbook.id,
            image_urls=[image_ref],
            taxonomy_ids=[taxonomy.id],
        ),
        user_id=user.id,
        portfolio_id=portfolio.id,
    )
    await TradeMetadataService(session).assign_annotation(trade.id, ann_def.id, 5, user.id)
    await NoteService(session).add_note(trade.id, TradeNoteCreate(content=note_content), user.id)
    await session.flush()


async def _assert_all_metadata_preserved(
    session: AsyncSession,
    *,
    trade_id: uuid.UUID,
    playbook_id: uuid.UUID,
    taxonomy_id: uuid.UUID,
    ann_def_id: uuid.UUID,
    journal: str,
    image_ref: str,
    note_content: str,
) -> Trade:
    session.expire_all()
    closed = await session.scalar(select(Trade).where(Trade.id == trade_id))
    assert closed is not None
    assert closed.is_manually_edited is True
    assert closed.journal == journal
    assert closed.playbook_id == playbook_id
    assert closed.image_urls == [image_ref]

    tag_ids = list((await session.execute(select(TradeTaxonomy.taxonomy_id).where(TradeTaxonomy.trade_id == trade_id))).scalars().all())
    assert tag_ids == [taxonomy_id]

    ann_rows = list(
        (await session.execute(select(TradeAnnotation.annotation_definition_id, TradeAnnotation.value_int).where(TradeAnnotation.trade_id == trade_id))).all()
    )
    assert ann_rows == [(ann_def_id, 5)]

    note_texts = list((await session.execute(select(TradeNote.content).where(TradeNote.trade_id == trade_id))).scalars().all())
    assert note_texts == [note_content]
    return closed


async def test_documented_open_single_leg_trade_closes_preserving_id_and_metadata(db_session: AsyncSession) -> None:
    user, portfolio, account, playbook, taxonomy, ann_def = await _seed(db_session)
    importer = ImportService(db_session)

    await importer.import_trades(
        content=_SINGLE_OPEN_XML,
        filename="open.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
    )
    open_trades = list((await db_session.execute(select(Trade).where(Trade.account_id == account.id))).scalars().all())
    assert len(open_trades) == 1
    assert open_trades[0].closed_at is None
    original_id = open_trades[0].id
    image_ref = f"tradesensei/trades/{user.id}/single.png"

    await _attach_all_metadata(
        db_session,
        trade=open_trades[0],
        user=user,
        portfolio=portfolio,
        playbook=playbook,
        taxonomy=taxonomy,
        ann_def=ann_def,
        journal="Single-leg thesis",
        image_ref=image_ref,
        note_content="Holding through earnings",
    )

    await importer.import_trades(
        content=_SINGLE_OPEN_AND_CLOSE_XML,
        filename="close.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
        overwrite_manually_edited=False,
    )

    all_trades = list((await db_session.execute(select(Trade).where(Trade.account_id == account.id))).scalars().all())
    assert [t.id for t in all_trades] == [original_id]
    closed = await _assert_all_metadata_preserved(
        db_session,
        trade_id=original_id,
        playbook_id=playbook.id,
        taxonomy_id=taxonomy.id,
        ann_def_id=ann_def.id,
        journal="Single-leg thesis",
        image_ref=image_ref,
        note_content="Holding through earnings",
    )
    assert closed.closed_at is not None
    assert closed.exit_price is not None
    assert closed.pnl is not None


async def test_documented_open_put_spread_closes_preserving_id_and_metadata(db_session: AsyncSession) -> None:
    user, portfolio, account, playbook, taxonomy, ann_def = await _seed(db_session)
    importer = ImportService(db_session)

    await importer.import_trades(
        content=_PUT_SPREAD_OPEN_XML,
        filename="spread_open.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
    )
    open_trades = list((await db_session.execute(select(Trade).where(Trade.account_id == account.id))).scalars().all())
    assert len(open_trades) == 1
    assert open_trades[0].is_combo is True
    assert open_trades[0].closed_at is None
    original_id = open_trades[0].id
    image_ref = f"tradesensei/trades/{user.id}/spread.png"

    await _attach_all_metadata(
        db_session,
        trade=open_trades[0],
        user=user,
        portfolio=portfolio,
        playbook=playbook,
        taxonomy=taxonomy,
        ann_def=ann_def,
        journal="SPY put spread thesis",
        image_ref=image_ref,
        note_content="Short 500/495 put spread",
    )

    await importer.import_trades(
        content=_PUT_SPREAD_OPEN_AND_CLOSE_XML,
        filename="spread_close.xml",
        broker=BrokerType.IBKR,
        portfolio_id=portfolio.id,
        account_id=account.id,
        user_id=user.id,
        overwrite_manually_edited=False,
    )

    all_trades = list((await db_session.execute(select(Trade).where(Trade.account_id == account.id))).scalars().all())
    assert [t.id for t in all_trades] == [original_id]
    closed = await _assert_all_metadata_preserved(
        db_session,
        trade_id=original_id,
        playbook_id=playbook.id,
        taxonomy_id=taxonomy.id,
        ann_def_id=ann_def.id,
        journal="SPY put spread thesis",
        image_ref=image_ref,
        note_content="Short 500/495 put spread",
    )
    assert closed.is_combo is True
    assert closed.closed_at is not None
    assert closed.pnl is not None
