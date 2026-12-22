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

"""Tests for credential-free sync error messages."""

import httpx
import pytest

from app.core.exceptions import BrokerReauthorizationRequiredError
from app.services.sync_error_redaction import format_safe_sync_error, redact_exception

pytestmark = pytest.mark.unit


def _status_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://broker.example.com/accounts?token=dummy-secret")
    return httpx.HTTPStatusError(f"error for {request.url}", request=request, response=httpx.Response(status_code, request=request))


@pytest.mark.parametrize(("status_code", "expected"), [(401, "rejected the login (HTTP 401)"), (500, "answered with HTTP 500")])
def test_http_errors_are_readable_without_url(status_code: int, expected: str) -> None:
    message = format_safe_sync_error(_status_error(status_code))
    assert expected in message
    assert "example.com" not in message
    assert "dummy-secret" not in message


def test_redact_exception_keeps_type_and_attributes() -> None:
    exc = BrokerReauthorizationRequiredError("Login dummy-secret expired", code="EXPIRED", authorization_id="auth-1")
    redact_exception(exc, ["dummy-secret"])
    assert str(exc) == "Login [REDACTED] expired"
    assert (exc.code, exc.authorization_id) == ("EXPIRED", "auth-1")
