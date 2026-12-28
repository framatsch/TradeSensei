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

"""Unit tests for scheduled sync fields and validation on AccountSettings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.account import AccountSettings

pytestmark = pytest.mark.unit


def test_account_settings_scheduled_sync_defaults() -> None:
    cfg = AccountSettings()
    assert cfg.scheduled_sync_enabled is False
    assert cfg.scheduled_sync_time == "07:00"
    assert cfg.scheduled_sync_weekdays == [0, 1, 2, 3, 4]
    assert cfg.scheduled_sync_timezone == "UTC"
    assert cfg.scheduled_sync_lookback_days == 7


@pytest.mark.parametrize("bad_time", ["7:00", "24:00", "12:60", "ab:cd", "07:00:00", ""])
def test_account_settings_rejects_invalid_scheduled_sync_time(bad_time: str) -> None:
    with pytest.raises(ValidationError):
        AccountSettings(scheduled_sync_time=bad_time)


def test_account_settings_sorts_valid_weekdays() -> None:
    cfg = AccountSettings(scheduled_sync_weekdays=[4, 0, 2])
    assert cfg.scheduled_sync_weekdays == [0, 2, 4]


@pytest.mark.parametrize("bad_weekdays", [[], [-1], [7], [0, 0], [True], ["0"]])
def test_account_settings_rejects_invalid_weekdays(bad_weekdays: list[object]) -> None:
    with pytest.raises(ValidationError):
        AccountSettings(scheduled_sync_weekdays=bad_weekdays)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_tz", ["", " UTC", "UTC ", "/Europe/Berlin", "../UTC", "Mars/Olympus"])
def test_account_settings_rejects_invalid_timezone(bad_tz: str) -> None:
    with pytest.raises(ValidationError):
        AccountSettings(scheduled_sync_timezone=bad_tz)


def test_account_settings_accepts_valid_iana_timezones() -> None:
    assert AccountSettings(scheduled_sync_timezone="Europe/Berlin").scheduled_sync_timezone == "Europe/Berlin"
    assert AccountSettings(scheduled_sync_timezone="America/New_York").scheduled_sync_timezone == "America/New_York"


@pytest.mark.parametrize("bad_days", [0, -1, 31, 365])
def test_account_settings_rejects_out_of_range_lookback_days(bad_days: int) -> None:
    with pytest.raises(ValidationError):
        AccountSettings(scheduled_sync_lookback_days=bad_days)


def test_account_settings_accepts_lookback_bounds() -> None:
    assert AccountSettings(scheduled_sync_lookback_days=1).scheduled_sync_lookback_days == 1
    assert AccountSettings(scheduled_sync_lookback_days=30).scheduled_sync_lookback_days == 30
