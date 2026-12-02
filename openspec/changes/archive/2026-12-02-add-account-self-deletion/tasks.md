## 1. Backend contract

- [x] 1.1 Verify that every FK to `users.id` has `ondelete="CASCADE"`, and that the ORM relationships do not null instead of delete. Write down any gap, and fix it with an Alembic migration only if one exists. (Result: all 17 FKs to `users.id` use `ondelete="CASCADE"`, and `User.trades` was given `cascade="all, delete-orphan"` so trades with `account_id IS NULL` are deleted instead of having `user_id` set to `NULL`; no DB schema gap, no migration.)
- [x] 1.2 Add `DeleteAccountRequest` (`password: str | None`, max 1024; `confirm: str | None`, max 50; camel/snake aliases consistent with the other user schemas, OpenAPI examples) to `app/schemas/user.py`
- [x] 1.3 Add domain errors `AccountDeletionCredentialsError` (→ 403 `INVALID_CREDENTIALS`) and `AccountDeletionConfirmationError` (→ 422 `CONFIRMATION_MISMATCH`) to `app/core/exceptions.py`, and map them in the API layer
- [x] 1.4 Extend `UserService.delete_user(user, data, *, request_context)`: provider-based verification (`verify_password` for local; `hmac.compare_digest` against the username for OAuth), delete, commit, then audit `user.deleted`. Emit `user.delete_rejected` on a failed confirmation.
- [x] 1.5 Add `StorageService.purge_user_objects(user_id)`: list and batch-delete the `daily-checkins/`, `trades/` and `playbooks/` prefixes for the user, log and swallow all S3 errors, and no-op when storage is not configured. Call it from `UserService` after the commit.
- [x] 1.7 (added during apply) Add `provider` to `UserRead` so the UI can choose the confirmation method (see design decision 8)
- [x] 1.6 Update `delete_me` in `app/api/v1/users.py`: accept the body, pass the request context, clear the `refresh_token` cookie (same attributes as logout) on 204, and document the 401/403/422 responses and the body in OpenAPI (read `.opencode/agents/openapi-docs.md`)

## 2. Backend tests

- [x] 2.1 Unit tests in `tests/test_user_service.py`: local correct/wrong/missing password, OAuth exact/case-mismatch/missing confirm, field of the other provider ignored, purge called only after a successful commit, purge failure swallowed, audit events contain no PII
- [x] 2.2 Integration test: create a user with a portfolio, account, trades, playbook, check-in and PAT, delete via the API, and assert that no rows reference the user id, the PAT returns 401 and the refresh cookie is expired
- [x] 2.3 Integration test: a PAT bearer on `DELETE /users/me` returns 401. Another user's data is unchanged.
- [x] 2.4 Run `/lint-check` (ruff, `mypy --strict`) and `/unit-test`

## 3. API client

- [x] 3.1 Run `/openapi-sync` and confirm that the generated delete function accepts the `DeleteAccountRequest` body

## 4. Frontend

- [x] 4.1 Add `useDeleteAccount()` to `hooks/useAuth.ts`: mutation with body, and on success the existing local logout (`useAuthStore.logout()`, `queryClient.clear()`) followed by `router.replace("/login?deleted=1")`. Map 403 to "Incorrect password." and 422 to "Confirmation does not match your username."
- [x] 4.2 Create `components/settings/DeleteAccountDialog.tsx` per the spec: focus on open, local password vs. OAuth typed username, button disabled until valid or while pending, Escape/Cancel reset the input, `role="alert"` for errors, `docs/DESIGN.md` compliant (opaque `panel-float`, `danger` tokens, no blur, no `dark:`)
- [x] 4.3 Add the "Danger zone" card at the end of `components/settings/GeneralSettings.tsx`: username, sign-in method, list of deleted data, **Delete my account** button
- [x] 4.4 Show the neutral "Your account has been deleted." notice on `/login` when `deleted=1` is set, next to the existing `OAuthErrorBanner`

## 5. Frontend tests

- [x] 5.1 Jest + RTL for `DeleteAccountDialog`: local and OAuth modes, button enablement, pending state, 403 and 422 messages, Escape reset, success → logout and redirect
- [x] 5.2 Jest test that `GeneralSettings` renders the Danger zone card as the last section
- [x] 5.3 Playwright: register a throwaway local user, delete the account via Settings, assert the `/login?deleted=1` notice, and assert that a login with the old credentials fails
- [x] 5.4 Run `npm run lint`, `tsc` and `npm test`

## 6. Docs & release

- [x] 6.1 Document the endpoint contract, the 403-vs-401 rationale and the typed-username limitation in `docs/authentication.md` and `docs/api-usage.md`
- [x] 6.2 Add a "Delete your account" section to the help/user guide (`docs/user-guide.md` and the in-app help, if it covers Settings)
- [x] 6.3 Add a CHANGELOG entry: **Added** Danger zone self-deletion; **Changed (BREAKING)** `DELETE /api/v1/users/me` requires a confirmation body
- [x] 6.4 Run `/ui-visual-check` on Settings → General and the dialog in dark and light themes at 375 px and desktop
