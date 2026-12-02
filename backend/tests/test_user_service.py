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

"""Unit tests for UserService — no database access (all repository calls mocked).

Every test patches :class:`~app.repositories.user_repository.UserRepository`
methods directly on the instance created inside
:class:`~app.services.user_service.UserService`.  No real database
connection is required.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

from app.core.exceptions import (
    AccountDeletionConfirmationError,
    AccountDeletionCredentialsError,
    UserAlreadyExistsError,
    UserNotFoundError,
)
from app.core.security import hash_password
from app.models.user import User
from app.schemas.user import DeleteAccountRequest, UserRead, UserUpdate
from app.services.pat_service import AuditContext
from app.services.storage_service import StorageService
from app.services.user_service import UserService

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user(
    *,
    id: uuid.UUID | None = None,
    username: str = "testuser",
    email: str = "test@example.com",
    is_active: bool = True,
) -> User:
    """Build a detached :class:`User` ORM instance for test use."""
    user = User()
    user.id = id if id is not None else uuid.uuid4()  # type: ignore[assignment]
    user.username = username  # type: ignore[assignment]
    user.email = email  # type: ignore[assignment]
    user.hashed_password = "hashed"  # type: ignore[assignment]
    user.provider = "local"  # type: ignore[assignment]
    user.provider_id = None  # type: ignore[assignment]
    user.is_active = is_active  # type: ignore[assignment]
    user.refresh_token_version = 0  # type: ignore[assignment]
    user.created_at = datetime.now(UTC)  # type: ignore[assignment]
    user.updated_at = datetime.now(UTC)  # type: ignore[assignment]
    return user


@pytest.fixture()
def mock_session() -> AsyncMock:
    """Return a mock :class:`AsyncSession`."""
    return AsyncMock()


@pytest.fixture()
def service(mock_session: AsyncMock) -> UserService:
    """Return a :class:`UserService` wired to a mock session."""
    return UserService(mock_session)


# ---------------------------------------------------------------------------
# get_user
# ---------------------------------------------------------------------------


class TestGetUser:
    """Tests for :meth:`UserService.get_user`."""

    async def test_get_user_returns_dto(self, service: UserService) -> None:
        """Should return a :class:`UserRead` DTO for an existing user."""
        user = _make_user()
        service._repo.get_by_id = AsyncMock(return_value=user)  # type: ignore[method-assign]

        result = await service.get_user(user.id)  # type: ignore[arg-type]

        assert isinstance(result, UserRead)
        assert result.username == "testuser"

    async def test_get_user_not_found_raises(self, service: UserService) -> None:
        """Should raise :class:`UserNotFoundError` if the user does not exist."""
        service._repo.get_by_id = AsyncMock(return_value=None)  # type: ignore[method-assign]

        with pytest.raises(UserNotFoundError):
            await service.get_user(uuid.uuid4())


# ---------------------------------------------------------------------------
# update_user
# ---------------------------------------------------------------------------


class TestUpdateUser:
    """Tests for :meth:`UserService.update_user`."""

    async def test_update_username_success(self, service: UserService) -> None:
        """Should update and return the new DTO when username is available."""
        user = _make_user(username="old_name")
        updated_user = _make_user(username="new_name")

        service._repo.get_by_username = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.get_by_email = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.update = AsyncMock(return_value=updated_user)  # type: ignore[method-assign]

        data = UserUpdate(username="new_name")
        result = await service.update_user(user, data)

        assert result.username == "new_name"

    async def test_update_username_taken_raises(self, service: UserService) -> None:
        """Should raise :class:`UserAlreadyExistsError` if username is taken."""
        user = _make_user(username="alice")
        existing = _make_user(username="bob", id=uuid.uuid4())

        service._repo.get_by_username = AsyncMock(return_value=existing)  # type: ignore[method-assign]

        data = UserUpdate(username="bob")
        with pytest.raises(UserAlreadyExistsError):
            await service.update_user(user, data)

    async def test_update_same_username_allowed(self, service: UserService) -> None:
        """Updating to the same username should not raise (no conflict check)."""
        user = _make_user(username="alice")

        service._repo.get_by_username = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.get_by_email = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.update = AsyncMock(return_value=user)  # type: ignore[method-assign]

        data = UserUpdate(username="alice")
        result = await service.update_user(user, data)
        assert result.username == "alice"

    async def test_update_email_taken_raises(self, service: UserService) -> None:
        """Should raise :class:`UserAlreadyExistsError` if email is taken."""
        user = _make_user(email="alice@example.com")
        existing = _make_user(email="bob@example.com", id=uuid.uuid4())

        service._repo.get_by_username = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.get_by_email = AsyncMock(return_value=existing)  # type: ignore[method-assign]

        data = UserUpdate(email="bob@example.com")
        with pytest.raises(UserAlreadyExistsError):
            await service.update_user(user, data)

    async def test_update_no_fields_is_noop(self, service: UserService) -> None:
        """An empty update should call repo.update with an empty dict."""
        user = _make_user()

        service._repo.get_by_username = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.get_by_email = AsyncMock(return_value=None)  # type: ignore[method-assign]
        service._repo.update = AsyncMock(return_value=user)  # type: ignore[method-assign]

        data = UserUpdate()
        result = await service.update_user(user, data)
        assert isinstance(result, UserRead)


# ---------------------------------------------------------------------------
# delete_user
# ---------------------------------------------------------------------------


class TestDeleteUser:
    """Tests for :meth:`UserService.delete_user`."""

    @staticmethod
    def _context() -> AuditContext:
        return AuditContext(
            method="DELETE",
            path="/api/v1/users/me",
            ip_address="127.0.0.1",
            forwarded_for=None,
            user_agent="pytest",
            request_id="req-1",
        )

    @staticmethod
    def _local_user(password: str = "correct-password") -> User:
        user = _make_user(username="frank")
        user.hashed_password = hash_password(password)  # type: ignore[assignment]
        return user

    @staticmethod
    def _oauth_user() -> User:
        user = _make_user(username="frank")
        user.provider = "google"  # type: ignore[assignment]
        user.hashed_password = None  # type: ignore[assignment]
        return user

    @pytest.fixture()
    def wired(self, service: UserService, mock_session: AsyncMock) -> tuple[UserService, MagicMock]:
        """Return the service with mocked repo, audit and storage plus a call recorder."""
        recorder = MagicMock()
        service._repo.delete = AsyncMock(side_effect=lambda user: recorder.delete(user))  # type: ignore[method-assign]
        mock_session.commit = AsyncMock(side_effect=lambda: recorder.commit())
        service._audit = MagicMock()
        storage = MagicMock()
        storage.purge_user_objects.side_effect = lambda user_id: recorder.purge(user_id)
        with patch("app.services.user_service.StorageService", return_value=storage):
            yield service, recorder  # type: ignore[misc]

    async def test_local_correct_password_deletes_commits_then_purges(self, wired: tuple[UserService, MagicMock]) -> None:
        """Delete, commit, and only then purge storage."""
        service, recorder = wired
        user = self._local_user()
        user_id = user.id

        await service.delete_user(user, DeleteAccountRequest(password="correct-password"), audit_context=self._context())

        assert [c[0] for c in recorder.method_calls] == ["delete", "commit", "purge"]
        recorder.purge.assert_called_once_with(user_id)
        assert service._audit.create_audit_event.call_args.kwargs["action"] == "user.deleted"  # type: ignore[attr-defined]

    @pytest.mark.parametrize("password", ["wrong", None, ""])
    async def test_local_wrong_or_missing_password_raises_and_deletes_nothing(self, wired: tuple[UserService, MagicMock], password: str | None) -> None:
        """Wrong, missing or empty password leaves everything untouched."""
        service, recorder = wired
        with pytest.raises(AccountDeletionCredentialsError):
            await service.delete_user(self._local_user(), DeleteAccountRequest(password=password), audit_context=self._context())
        assert recorder.method_calls == []
        kwargs = service._audit.create_audit_event.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["action"] == "user.delete_rejected"
        assert kwargs["status_code"] == 403

    async def test_oauth_exact_username_deletes(self, wired: tuple[UserService, MagicMock]) -> None:
        """OAuth users confirm with their exact username."""
        service, recorder = wired
        await service.delete_user(self._oauth_user(), DeleteAccountRequest(confirm="frank"), audit_context=self._context())
        assert [c[0] for c in recorder.method_calls] == ["delete", "commit", "purge"]

    @pytest.mark.parametrize("confirm", ["Frank", "frank ", " frank", "fran", None])
    async def test_oauth_mismatch_raises_and_deletes_nothing(self, wired: tuple[UserService, MagicMock], confirm: str | None) -> None:
        """Case, whitespace and missing mismatches are rejected."""
        service, recorder = wired
        with pytest.raises(AccountDeletionConfirmationError):
            await service.delete_user(self._oauth_user(), DeleteAccountRequest(confirm=confirm), audit_context=self._context())
        assert recorder.method_calls == []
        assert service._audit.create_audit_event.call_args.kwargs["status_code"] == 422  # type: ignore[attr-defined]

    async def test_field_of_other_provider_is_ignored(self, wired: tuple[UserService, MagicMock]) -> None:
        """A correct ``confirm`` does not replace the password for local users."""
        service, recorder = wired
        with pytest.raises(AccountDeletionCredentialsError):
            await service.delete_user(self._local_user(), DeleteAccountRequest(confirm="frank"), audit_context=self._context())
        with pytest.raises(AccountDeletionConfirmationError):
            await service.delete_user(self._oauth_user(), DeleteAccountRequest(password="correct-password"), audit_context=self._context())
        assert recorder.method_calls == []

    async def test_audit_events_contain_no_pii(self, wired: tuple[UserService, MagicMock]) -> None:
        """Audit payloads never carry email, username, password or confirmation."""
        service, _ = wired
        user = self._local_user()
        with pytest.raises(AccountDeletionCredentialsError):
            await service.delete_user(user, DeleteAccountRequest(password="s3cret-guess"), audit_context=self._context())
        await service.delete_user(user, DeleteAccountRequest(password="correct-password"), audit_context=self._context())

        for call in service._audit.create_audit_event.call_args_list:  # type: ignore[attr-defined]
            kwargs = call.kwargs
            assert kwargs["email"] is None
            assert kwargs["metadata"] == {"provider": "local"}
            blob = str(kwargs)
            for secret in ("s3cret-guess", "correct-password", "frank", "test@example.com"):
                assert secret not in blob

    async def test_commit_failure_skips_purge_and_audit(self, wired: tuple[UserService, MagicMock], mock_session: AsyncMock) -> None:
        """A failed commit must not purge files or report success."""
        service, recorder = wired
        mock_session.commit = AsyncMock(side_effect=RuntimeError("db down"))
        with pytest.raises(RuntimeError):
            await service.delete_user(self._local_user(), DeleteAccountRequest(password="correct-password"), audit_context=self._context())
        recorder.purge.assert_not_called()
        service._audit.create_audit_event.assert_not_called()  # type: ignore[attr-defined]


class TestPurgeUserObjects:
    """Tests for :meth:`StorageService.purge_user_objects`."""

    @pytest.mark.parametrize(
        ("backend", "bucket"),
        [
            (None, "bucket"),
            ("", "bucket"),
            ("s3", None),
            ("s3", ""),
        ],
    )
    def test_noop_when_storage_not_configured(self, backend: str | None, bucket: str | None) -> None:
        """No client is created unless both storage backend and bucket are set."""
        with patch("app.services.storage_service.settings") as cfg, patch.object(StorageService, "_s3_client_internal", new_callable=PropertyMock) as client:
            cfg.storage_backend = backend
            cfg.storage_bucket = bucket
            StorageService().purge_user_objects(uuid.uuid4())
        client.assert_not_called()

    def test_deletes_all_three_prefixes_in_batches(self) -> None:
        """Every per-user prefix is listed and its keys batch-deleted."""
        user_id = uuid.uuid4()
        s3 = MagicMock()
        s3.get_paginator.return_value.paginate.return_value = [{"Contents": [{"Key": "a"}, {"Key": "b"}]}]
        s3.delete_objects.return_value = {}
        with (
            patch("app.services.storage_service.settings") as cfg,
            patch.object(StorageService, "_s3_client_internal", new_callable=PropertyMock, return_value=s3),
        ):
            cfg.storage_backend = "s3"
            cfg.storage_bucket = "bucket"
            StorageService().purge_user_objects(user_id)

        prefixes = [c.kwargs["Prefix"] for c in s3.get_paginator.return_value.paginate.call_args_list]
        assert prefixes == [f"daily-checkins/{user_id}/", f"trades/{user_id}/", f"playbooks/{user_id}/"]
        assert s3.delete_objects.call_count == 3

    def test_storage_errors_are_swallowed(self) -> None:
        """An S3 failure is logged as a warning and never raised."""
        s3 = MagicMock()
        s3.get_paginator.side_effect = RuntimeError("s3 down")
        with (
            patch("app.services.storage_service.settings") as cfg,
            patch.object(StorageService, "_s3_client_internal", new_callable=PropertyMock, return_value=s3),
            patch("app.services.storage_service.logger") as log,
        ):
            cfg.storage_backend = "s3"
            cfg.storage_bucket = "bucket"
            StorageService().purge_user_objects(uuid.uuid4())
        assert log.warning.call_count == 3

    def test_first_prefix_error_still_purges_remaining_prefixes(self) -> None:
        """A failure on one prefix logs a warning and continues with the remaining prefixes."""
        user_id = uuid.uuid4()
        s3 = MagicMock()
        paginator = MagicMock()
        paginator.paginate.side_effect = [
            RuntimeError("first prefix failed"),
            [{"Contents": [{"Key": "t1"}]}],
            [{"Contents": [{"Key": "p1"}]}],
        ]
        s3.get_paginator.return_value = paginator
        s3.delete_objects.return_value = {}
        with (
            patch("app.services.storage_service.settings") as cfg,
            patch.object(StorageService, "_s3_client_internal", new_callable=PropertyMock, return_value=s3),
            patch("app.services.storage_service.logger") as log,
        ):
            cfg.storage_backend = "s3"
            cfg.storage_bucket = "bucket"
            StorageService().purge_user_objects(user_id)

        log.warning.assert_called_once()
        assert s3.delete_objects.call_count == 2

    def test_delete_objects_partial_errors_log_warning(self) -> None:
        """Partial failures returned in ``delete_objects()['Errors']`` log a warning without raising."""
        user_id = uuid.uuid4()
        s3 = MagicMock()
        s3.get_paginator.return_value.paginate.side_effect = [
            [{"Contents": [{"Key": "a"}]}],
            [],
            [],
        ]
        s3.delete_objects.return_value = {"Errors": [{"Key": "a", "Code": "InternalError"}]}
        with (
            patch("app.services.storage_service.settings") as cfg,
            patch.object(StorageService, "_s3_client_internal", new_callable=PropertyMock, return_value=s3),
            patch("app.services.storage_service.logger") as log,
        ):
            cfg.storage_backend = "s3"
            cfg.storage_bucket = "bucket"
            StorageService().purge_user_objects(user_id)

        log.warning.assert_called_once()
        assert str(user_id) in str(log.warning.call_args)
