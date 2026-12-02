## Why

`DELETE /api/v1/users/me` permanently deletes the user and all owned data, but it requires nothing beyond a valid access JWT: no password, no typed confirmation. Users also have no way to reach it from the UI. VisioTrade already ships self-deletion behind a Danger Zone with credential confirmation. Both apps should follow one contract and one UI pattern so users and operators see the same behaviour, and so a stolen access token or a stray API call cannot wipe an account.

## What Changes

- **BREAKING**: `DELETE /api/v1/users/me` requires a JSON body `DeleteAccountRequest`:
  - local accounts: `{ "password": "<current password>" }`. A wrong or missing password returns **403** `INVALID_CREDENTIALS` and deletes nothing.
  - OAuth accounts (`provider != "local"`): `{ "confirm": "<exact username>" }`. A mismatch returns **422** `CONFIRMATION_MISMATCH` and deletes nothing.
  - Success stays **204**. The response clears the `refresh_token` cookie.
- After the database commit, the backend makes a best-effort purge of the user's object-storage files (check-in screenshots, trade images, playbook attachments under `<prefix><user_id>/`). A purge failure is logged and never undoes the deletion.
- Audit log events `user.deleted` (success) and `user.delete_rejected` (failed confirmation) are emitted, with user id and provider only and no PII.
- New **Danger Zone** card at the end of Settings → General: a short warning, a summary of what is deleted, and a **Delete my account** button.
- New confirmation dialog: lists the deleted data, asks for the password (local) or the typed username (OAuth), and keeps the destructive button disabled until the input is valid. Errors stay inside the dialog. On success the client clears the auth store and query cache and lands on `/login?deleted=1`, where a neutral notice confirms the deletion.
- Wording, structure and validation match VisioTrade (`Danger zone` / `Delete my account` / password or typed username). VisioTrade aligns its copy in its own change `unify-settings-chrome-and-account-deletion`.

## Capabilities

### New Capabilities
- `account-self-deletion`: confirmed self-deletion of the signed-in user. Covers the API contract, data and file cleanup, session termination, the Danger Zone UI and the post-deletion landing.

### Modified Capabilities
<!-- None: no existing spec covers user self-deletion. The "Danger Zone" in `account-management` concerns trading accounts and stays unchanged. -->

## Impact

- **Backend**: `app/api/v1/users.py` (`delete_me` body, cookie clearing, OpenAPI responses), `app/schemas/user.py` (`DeleteAccountRequest`), `app/services/user_service.py` (`delete_user` confirmation, audit, storage purge), `app/services/storage_service.py` (prefix purge helper), new domain errors in `app/core/exceptions.py`.
- **Frontend**: `components/settings/GeneralSettings.tsx` (Danger Zone card), new `components/settings/DeleteAccountDialog.tsx`, new hook `useDeleteAccount` in `hooks/useAuth.ts`, `/login` notice, regenerated API client (`/openapi-sync`).
- **API consumers**: callers of `DELETE /users/me` without a body now get 422. No first-party caller exists (no UI, and MCP does not expose it).
- **Tests**: backend unit and integration tests for the confirmation paths. Jest + RTL tests for the dialog. One Playwright happy path.
- **Docs**: `docs/API.md` (or the equivalent endpoint reference), help page for Settings, CHANGELOG.
