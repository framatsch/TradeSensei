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

"""Input schema of the MCP tool ``get_performance_report``."""

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, model_validator


class PerformanceReportParams(BaseModel):
    """Selection of the closed trades that a report covers."""

    # A misspelled field must not turn into a report about more than was asked for.
    model_config = ConfigDict(extra="forbid")

    portfolio_id: uuid.UUID
    account_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def validate_period(self) -> "PerformanceReportParams":
        """Refuse a period that ends before it starts."""
        if self.date_from is not None and self.date_to is not None and self.date_from > self.date_to:
            raise ValueError("date_from must not be later than date_to")
        return self
