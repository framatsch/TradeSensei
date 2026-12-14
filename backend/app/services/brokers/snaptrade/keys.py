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


"""Account property keys used by the SnapTrade integration."""

from typing import Final

from app.core.constants import (
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_BOUND_ACCOUNT_ID_KEY,
    SNAPTRADE_CLIENT_ID_KEY,
    SNAPTRADE_CONSUMER_KEY_KEY,
    SNAPTRADE_INSTITUTION_NAME_KEY,
)
from app.utils.snaptrade_client import SNAPTRADE_AUTHORIZATION_EXPIRED_CODE

SNAPTRADE_CREDENTIAL_KEYS: Final = (SNAPTRADE_CLIENT_ID_KEY, SNAPTRADE_CONSUMER_KEY_KEY)
SNAPTRADE_ACTIVE_LINK_KEYS: Final = (
    SNAPTRADE_ACCOUNT_ID_KEY,
    SNAPTRADE_AUTHORIZATION_ID_KEY,
    SNAPTRADE_INSTITUTION_NAME_KEY,
)

__all__ = [
    "SNAPTRADE_ACCOUNT_ID_KEY",
    "SNAPTRADE_ACTIVE_LINK_KEYS",
    "SNAPTRADE_AUTHORIZATION_EXPIRED_CODE",
    "SNAPTRADE_AUTHORIZATION_ID_KEY",
    "SNAPTRADE_BOUND_ACCOUNT_ID_KEY",
    "SNAPTRADE_CLIENT_ID_KEY",
    "SNAPTRADE_CONSUMER_KEY_KEY",
    "SNAPTRADE_CREDENTIAL_KEYS",
    "SNAPTRADE_INSTITUTION_NAME_KEY",
]
