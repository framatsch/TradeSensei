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

"""Permissions of a personal access token for the MCP connection."""

from enum import StrEnum


class TokenPermission(StrEnum):
    """What an MCP client may do with a token. Each tool needs at most one of them."""

    TRADES_READ = "trades:read"
    TRADES_DOCUMENT = "trades:document"
    TRADES_EDIT = "trades:edit"
    CHECKINS_READ = "checkins:read"
    CHECKINS_WRITE = "checkins:write"
    PLAYBOOKS_READ = "playbooks:read"
    PLAYBOOKS_WRITE = "playbooks:write"
    TAGS_WRITE = "tags:write"
    REPORTS_READ = "reports:read"
    IMPORT_RUN = "import:run"


PERMISSION_LABELS: dict[TokenPermission, str] = {
    TokenPermission.TRADES_READ: "Read trades",
    TokenPermission.TRADES_DOCUMENT: "Document trades",
    TokenPermission.TRADES_EDIT: "Change trades",
    TokenPermission.CHECKINS_READ: "Read check-ins",
    TokenPermission.CHECKINS_WRITE: "Change check-ins",
    TokenPermission.PLAYBOOKS_READ: "Read playbooks",
    TokenPermission.PLAYBOOKS_WRITE: "Change playbooks",
    TokenPermission.TAGS_WRITE: "Change tags and annotations",
    TokenPermission.REPORTS_READ: "Read reports",
    TokenPermission.IMPORT_RUN: "Start broker import",
}
"""Names shown in the settings and in refusals."""

REQUIRED_PERMISSIONS: dict[TokenPermission, TokenPermission] = {
    TokenPermission.TRADES_DOCUMENT: TokenPermission.TRADES_READ,
    TokenPermission.TRADES_EDIT: TokenPermission.TRADES_READ,
    TokenPermission.CHECKINS_WRITE: TokenPermission.CHECKINS_READ,
    TokenPermission.PLAYBOOKS_WRITE: TokenPermission.PLAYBOOKS_READ,
}
"""The reading permission that a changing one cannot be without."""

DEFAULT_PERMISSIONS: tuple[TokenPermission, ...] = (
    TokenPermission.TRADES_READ,
    TokenPermission.CHECKINS_READ,
    TokenPermission.PLAYBOOKS_READ,
    TokenPermission.REPORTS_READ,
)
"""Preset "Read only", which a new token gets if none is stated."""


def missing_requirement(permissions: set[TokenPermission]) -> tuple[TokenPermission, TokenPermission] | None:
    """Return a changing permission and the reading one that is missing for it, or ``None``."""
    return next(((permission, needed) for permission, needed in REQUIRED_PERMISSIONS.items() if permission in permissions and needed not in permissions), None)
