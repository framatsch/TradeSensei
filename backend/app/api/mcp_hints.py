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
"""Hints that tell an MCP client whether a tool reads or changes data.

Clients use them to ask the user before a call. The server enforces the
permissions of the token regardless.
"""

READ_ONLY: dict[str, bool] = {"readOnlyHint": True}
ADDS: dict[str, bool] = {"readOnlyHint": False, "destructiveHint": False}
CHANGES: dict[str, bool] = {"readOnlyHint": False, "destructiveHint": True}
