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

"""Unit tests for the pure scheduler logic, redaction, and broker-agnostic guard."""

from __future__ import annotations

import inspect
import re
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.core.exceptions import ConfigurationError, FlexAPIError
from app.main import create_app
from app.schemas.account import AccountSettings
from app.services import scheduled_sync
from app.services.scheduled_sync import DueSlot, check_schedule_due, compute_sync_window
from app.services.sync_error_redaction import format_safe_sync_error

pytestmark = pytest.mark.unit


def test_scheduled_sync_is_broker_agnostic() -> None:
    source = inspect.getsource(scheduled_sync)
    forbidden = re.compile(r"\b(?:BrokerType|AccountType)\.(?:IBKR|SCHWAB|SNAPTRADE|GENERIC)\b")
    assert forbidden.findall(source) == []


def test_check_schedule_due_disabled_returns_none() -> None:
    cfg = AccountSettings(scheduled_sync_enabled=False, scheduled_sync_time="07:00", scheduled_sync_timezone="UTC")
    assert check_schedule_due(cfg, datetime(2026, 12, 22, 7, 5, tzinfo=UTC)) is None


def test_check_schedule_due_weekday_and_window_bounds() -> None:
    cfg = AccountSettings(
        scheduled_sync_enabled=True,
        scheduled_sync_time="07:00",
        scheduled_sync_weekdays=[0, 1, 2, 3, 4],
        scheduled_sync_timezone="UTC",
    )
    # Tuesday before 07:00
    assert check_schedule_due(cfg, datetime(2026, 12, 22, 6, 59, tzinfo=UTC)) is None
    # Tuesday exact 07:00
    assert check_schedule_due(cfg, datetime(2026, 12, 22, 7, 0, tzinfo=UTC)) == DueSlot(
        slot_date=date(2026, 12, 22),
        scheduled_at_utc=datetime(2026, 12, 22, 7, 0, tzinfo=UTC),
    )
    # Tuesday +59m still inside missed window
    assert check_schedule_due(cfg, datetime(2026, 12, 22, 7, 59, tzinfo=UTC)) is not None
    # Tuesday +60m outside missed window
    assert check_schedule_due(cfg, datetime(2026, 12, 22, 8, 0, tzinfo=UTC)) is None
    # Sunday (weekday 6) not selected
    assert check_schedule_due(cfg, datetime(2026, 12, 20, 7, 0, tzinfo=UTC)) is None


def test_check_schedule_due_dst_spring_forward() -> None:
    # Europe/Berlin springs forward on 2026-03-29 (CET UTC+1 -> CEST UTC+2).
    cfg = AccountSettings(
        scheduled_sync_enabled=True,
        scheduled_sync_time="07:00",
        scheduled_sync_weekdays=[6],
        scheduled_sync_timezone="Europe/Berlin",
    )
    # 07:00 CEST is 05:00 UTC (not 06:00 UTC).
    assert check_schedule_due(cfg, datetime(2026, 3, 29, 4, 59, tzinfo=UTC)) is None
    slot = check_schedule_due(cfg, datetime(2026, 3, 29, 5, 0, tzinfo=UTC))
    assert slot == DueSlot(slot_date=date(2026, 3, 29), scheduled_at_utc=datetime(2026, 3, 29, 5, 0, tzinfo=UTC))


def test_check_schedule_due_dst_fall_back_runs_once_at_first_occurrence() -> None:
    # Europe/Berlin falls back on 2026-10-25 (CEST UTC+2 -> CET UTC+1).
    cfg = AccountSettings(
        scheduled_sync_enabled=True,
        scheduled_sync_time="02:30",
        scheduled_sync_weekdays=[6],
        scheduled_sync_timezone="Europe/Berlin",
    )
    # First 02:30 (CEST) = 00:30 UTC
    slot = check_schedule_due(cfg, datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
    assert slot == DueSlot(slot_date=date(2026, 10, 25), scheduled_at_utc=datetime(2026, 10, 25, 0, 30, tzinfo=UTC))
    # Second 02:30 (CET) = 01:30 UTC is 60 minutes after fold=0 -> outside window, so not run twice.
    assert check_schedule_due(cfg, datetime(2026, 10, 25, 1, 30, tzinfo=UTC)) is None

    # Regular 07:00 CET = 06:00 UTC.
    cfg_morning = AccountSettings(
        scheduled_sync_enabled=True,
        scheduled_sync_time="07:00",
        scheduled_sync_weekdays=[6],
        scheduled_sync_timezone="Europe/Berlin",
    )
    assert check_schedule_due(cfg_morning, datetime(2026, 10, 25, 5, 0, tzinfo=UTC)) is None
    assert check_schedule_due(cfg_morning, datetime(2026, 10, 25, 6, 0, tzinfo=UTC)) == DueSlot(
        slot_date=date(2026, 10, 25),
        scheduled_at_utc=datetime(2026, 10, 25, 6, 0, tzinfo=UTC),
    )


def test_check_schedule_due_missed_start_across_midnight_uses_scheduled_day() -> None:
    cfg = AccountSettings(
        scheduled_sync_enabled=True,
        scheduled_sync_time="23:30",
        scheduled_sync_weekdays=[0, 1, 2, 3, 4],  # Mon-Fri
        scheduled_sync_timezone="UTC",
    )
    # Saturday 00:15 UTC is 45 min after Friday 23:30 -> due with Friday's slot_date.
    slot = check_schedule_due(cfg, datetime(2026, 12, 26, 0, 15, tzinfo=UTC))
    assert slot == DueSlot(slot_date=date(2026, 12, 25), scheduled_at_utc=datetime(2026, 12, 25, 23, 30, tzinfo=UTC))
    # Monday 00:15 UTC follows Sunday (unselected) -> None.
    assert check_schedule_due(cfg, datetime(2026, 12, 28, 0, 15, tzinfo=UTC)) is None


def test_compute_sync_window_covers_weekend_outage_and_cap() -> None:
    # Two-day lookback on Monday after Friday success -> reaches back to Friday (4 days).
    monday = datetime(2026, 12, 21, 7, 0, tzinfo=UTC)
    friday = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    days, from_date = compute_sync_window(2, friday, monday)
    assert days == 4
    assert from_date == "20261217"

    # Ten days without success -> days == 11 (covers all 10 days + 1).
    ten_days_ago = datetime(2026, 12, 11, 7, 0, tzinfo=UTC)
    days, from_date = compute_sync_window(7, ten_days_ago, monday)
    assert days == 11
    assert from_date == "20261210"

    # Outage longer than 365 days caps at 365.
    ancient = datetime(2024, 1, 1, 7, 0, tzinfo=UTC)
    days, from_date = compute_sync_window(7, ancient, monday)
    assert days == 365
    assert from_date == "20251221"

    # No previous success uses configured lookback.
    days, from_date = compute_sync_window(7, None, monday)
    assert days == 7
    assert from_date == "20261214"


def test_format_safe_sync_error_redacts_secrets_and_masks_unknowns() -> None:
    msg = format_safe_sync_error(
        FlexAPIError("IBKR rejected token SECRET_TOK_123 at https://example.com?t=OTHER_QUERY_SECRET&q=1"),
        secrets=["SECRET_TOK_123"],
    )
    assert "SECRET_TOK_123" not in msg
    assert "OTHER_QUERY_SECRET" not in msg
    assert "[REDACTED]" in msg

    cfg_msg = format_safe_sync_error(ConfigurationError("Login expired for key MY_API_KEY"), secrets=["MY_API_KEY"])
    assert cfg_msg == "Login expired for key [REDACTED]"

    assert format_safe_sync_error(TimeoutError("boom")) == "Sync timed out after 10 minutes."
    assert format_safe_sync_error(RuntimeError("internal secret traceback MY_API_KEY")) == "Sync failed due to an unexpected error."


async def test_lifespan_starts_and_cancels_scheduler_task() -> None:
    app = create_app()
    fake_loop = AsyncMock()
    with (
        patch("app.main.run_migrations_on_startup", new=AsyncMock()),
        patch("app.main.run_scheduler_loop", new=fake_loop),
    ):
        async with app.router.lifespan_context(app):
            assert hasattr(app.state, "scheduled_sync_task")
            assert app.state.scheduled_sync_task is not None
        assert app.state.scheduled_sync_task.done()
