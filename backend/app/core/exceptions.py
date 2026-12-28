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

"""Domain-level exceptions for the Trade Sensei application."""

from app.core.constants import SCHWAB_REQUEST_REJECTED, SCHWAB_TOKEN_SOURCE_REMOTE


class TradeNotFoundError(Exception):
    """Raised when a trade cannot be found by its identifier."""


class TradeValidationError(ValueError):
    """Raised when trade business-rule validation fails."""


class ExecutionNotFoundError(Exception):
    """Raised when an execution cannot be found by its identifier."""


class ExecutionValidationError(ValueError):
    """Raised when execution business-rule validation fails."""


class SavedTradeFilterNotFoundError(Exception):
    """Raised when a saved trade filter cannot be found."""


class SavedCheckinFilterNotFoundError(Exception):
    """Raised when a saved checkin filter cannot be found."""


class SavedCheckinFilterConflictError(Exception):
    """Raised when a saved checkin filter operation conflicts with existing data."""


class SavedTradeFilterPermissionError(PermissionError):
    """Raised when a user cannot modify a saved trade filter."""


class SavedTradeFilterValidationError(ValueError):
    """Raised when a saved trade filter definition is invalid."""


class SavedDashboardViewNotFoundError(Exception):
    """Raised when a saved dashboard view cannot be found."""


class SavedDashboardViewPermissionError(PermissionError):
    """Raised when a user cannot modify a saved dashboard view."""


class InvalidCursorError(ValueError):
    """Raised when a pagination cursor cannot be decoded."""


class UserAlreadyExistsError(Exception):
    """Raised when a registration uses a username or email that already exists."""


class InvalidCredentialsError(Exception):
    """Raised when a login attempt supplies incorrect credentials."""


class AccountDeletionCredentialsError(Exception):
    """Raised when the password confirming an account deletion is wrong or missing."""


class AccountDeletionConfirmationError(Exception):
    """Raised when the typed username confirming an account deletion does not match."""


class AccountNotFoundError(Exception):
    """Raised when an account cannot be found for the requesting user."""


class AccountLinkConflictError(Exception):
    """Raised when linking a broker sub-account would violate the 1:1 link rule."""


class SnapTradeSubAccountNotFoundError(AccountNotFoundError):
    """Raised when a SnapTrade sub-account does not exist for the given credentials."""


class InvalidTokenError(Exception):
    """Raised when a JWT cannot be decoded or has an invalid sub claim."""


class UserNotFoundError(Exception):
    """Raised when a user cannot be found by their identifier."""


class ImportParseError(ValueError):
    """Raised when a broker import file cannot be parsed."""


class UnsupportedBrokerError(ValueError):
    """Raised when a broker type is not supported."""


class PlaybookNotFoundError(Exception):
    """Raised when a playbook cannot be found for the requesting user."""


class PlaybookAlreadyExistsError(ValueError):
    """Raised when a playbook name already exists for the requesting user."""


class TagNotFoundError(Exception):
    """Raised when a tag cannot be found for the requesting user."""


class NoteNotFoundError(Exception):
    """Raised when a trade note cannot be found."""


class CorporateActionNotFoundError(Exception):
    """Raised when a corporate action cannot be found for the requesting user."""


class CorporateActionConflictError(ValueError):
    """Raised when a corporate action collides on user/symbol/effective date."""


class BrokerRawTransactionNotFoundError(Exception):
    """Raised when a BrokerRawTransaction cannot be found."""


class ImportNotAllowedError(ValueError):
    """Raised when a file import is not permitted for the given account type."""


class ImportAccountMismatchError(ValueError):
    """Raised when Schwab file accounts do not match the target account."""


class ConfigurationError(Exception):
    """Raised when a required configuration value is missing or invalid."""


class BrokerReauthorizationRequiredError(ConfigurationError):
    """Raised when a broker connection must be re-authorized by the user.

    Attributes:
        code: Stable machine-readable code (e.g. ``SNAPTRADE_AUTHORIZATION_EXPIRED``).
        authorization_id: Broker-side connection identifier to reconnect, if known.
    """

    def __init__(self, message: str, *, code: str, authorization_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.authorization_id = authorization_id


class SchwabTokenSourceRemoteError(ConfigurationError):
    """Raised when a local Schwab OAuth action is requested for a remote-token-source account.

    Attributes:
        code: Stable machine-readable code (``SCHWAB_TOKEN_SOURCE_REMOTE``).
    """

    def __init__(self, message: str, *, code: str = SCHWAB_TOKEN_SOURCE_REMOTE) -> None:
        super().__init__(message)
        self.code = code


class SchwabRequestRejectedError(ConfigurationError):
    """Raised when Schwab refuses a connection test made with a token-service access token.

    The token service delivered a token, so the token source works; Schwab answered
    HTTP 401/403 to the API call itself.

    Attributes:
        code: Stable machine-readable code (``SCHWAB_REQUEST_REJECTED``).
        status_code: HTTP status Schwab answered with.
        app_id: Token-service app identifier the token came from, if known.
        source: Token source of the account (``remote``).
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        app_id: str | None,
        source: str,
        code: str = SCHWAB_REQUEST_REJECTED,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.app_id = app_id
        self.source = source


class UpstreamServiceUnavailableError(ConfigurationError):
    """Raised when an upstream broker API is temporarily unavailable.

    Attributes:
        retry_after: Seconds after which a retry makes sense, if known.
    """

    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class UnsupportedContentTypeError(ValueError):
    """Raised when an uploaded file has an unsupported content type."""


class ImportAlreadyRunningError(Exception):
    """Raised when an import is refused because the account is busy with another one."""


class ImportNotPossibleError(Exception):
    """Raised when an account cannot be imported automatically. The message states the reason."""


class PersonalAccessTokenNotFoundError(Exception):
    """Raised when a personal access token is not found for the user."""


class PersonalAccessTokenInactiveError(Exception):
    """Raised when a revoked or expired personal access token is edited."""


class Spec5NotDeployedError(Exception):
    """Raised when Daily Check-in schema artifacts are unavailable."""


class FlexAPIError(Exception):
    """Raised when the IBKR Flex Web Service API returns an error."""


class FlexConnectionError(FlexAPIError):
    """Raised when no connection to the IBKR Flex Web Service could be established."""


class RateLimitError(FlexAPIError):
    """Raised when the IBKR Flex API rate limit is exceeded.

    Attributes:
        wait_seconds: Number of seconds to wait before retrying, as
            reported by the IBKR error message.
    """

    def __init__(self, message: str, wait_seconds: int) -> None:
        """Initialise with a message and the suggested wait time.

        Args:
            message: Human-readable error description from IBKR.
            wait_seconds: Suggested retry delay in seconds.
        """
        super().__init__(message)
        self.wait_seconds = wait_seconds


class CheckinFieldDefinitionNotFoundError(Exception):
    """Raised when a check-in field definition is not found."""


class CheckinFieldDefinitionValidationError(ValueError):
    """Raised when a check-in field definition validation fails."""


class MarketPhaseDefinitionNotFoundError(Exception):
    """Raised when a market phase definition is not found."""


class MarketPhaseDefinitionValidationError(ValueError):
    """Raised when a market phase definition validation fails."""


class DailyCheckinNotFoundError(Exception):
    """Raised when a daily check-in is not found."""


class DailyCheckinValidationError(ValueError):
    """Raised when a daily check-in validation fails."""


class DailyCheckinAlreadyExistsError(DailyCheckinValidationError):
    """Raised when a daily check-in already exists for the given date."""


class PortfolioNotFoundError(Exception):
    """Raised when a portfolio is not found."""


class PortfolioValidationError(ValueError):
    """Raised when a portfolio validation fails."""


class MarketIndexDefinitionNotFoundError(Exception):
    """Raised when a market index definition is not found."""


class MarketIndexDefinitionValidationError(ValueError):
    """Raised when a market index definition validation fails."""


class TaxonomyNotFoundError(Exception):
    """Raised when a taxonomy definition is not found."""


class TaxonomyValidationError(ValueError):
    """Raised when taxonomy validation or integrity checks fail."""


class TaxonomyInUseError(TaxonomyValidationError):
    """Raised when a scope is removed that assignments of the taxonomy still need."""


class AnnotationDefinitionNotFoundError(Exception):
    """Raised when an annotation definition is not found."""


class AnnotationDefinitionValidationError(ValueError):
    """Raised when annotation definition validation or integrity checks fail."""


class MetadataAssignmentNotFoundError(Exception):
    """Raised when a taxonomy or annotation assignment is not found."""


class MetadataAssignmentValidationError(ValueError):
    """Raised when metadata assignment validation or integrity checks fail."""


class PlaybookAttachmentNotFoundError(Exception):
    """Raised when a playbook attachment is not found."""


class PlaybookLinkNotFoundError(Exception):
    """Raised when a playbook link is not found."""


class GenericFormatValidationError(ValueError):
    """All-or-nothing generic validation failure containing safe issues only."""

    def __init__(self, errors: list[dict[str, object]]) -> None:
        """Retain safe structured issues for the HTTP boundary."""
        super().__init__("Generic execution file validation failed")
        self.errors = errors
