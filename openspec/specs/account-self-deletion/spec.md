# account-self-deletion Specification

## Purpose
Define confirmed user self-deletion across backend and frontend: provider-specific confirmation on `DELETE /api/v1/users/me` (current password for local accounts, exact username for OAuth accounts), complete database cascade and best-effort post-commit object-storage cleanup, refresh cookie and session termination, PII-free deletion audit events, the Settings → General **Danger zone** card and confirmation modal, and the neutral post-deletion landing on `/login?deleted=1`.

## Requirements

### Requirement: Confirmed Self-Deletion Endpoint
`DELETE /api/v1/users/me` SHALL require a JWT-authenticated user and a JSON body `DeleteAccountRequest` with the optional fields `password` (max 1024 characters) and `confirm` (max 50 characters). For a user with `provider = "local"` the system SHALL verify `password` against the stored bcrypt hash. For any other provider the system SHALL require `confirm` to equal the username exactly (case-sensitive, untrimmed, constant-time comparison), and SHALL ignore the field that does not apply to the user's provider. On success the system SHALL respond with HTTP 204. Personal access tokens SHALL NOT be accepted.

#### Scenario: Local user confirms with the correct password
- **WHEN** a local user sends `DELETE /api/v1/users/me` with `{"password": "<current password>"}`
- **THEN** the response is HTTP 204 and the user row no longer exists

#### Scenario: Local user sends a wrong password
- **WHEN** a local user sends `DELETE /api/v1/users/me` with `{"password": "wrong"}`
- **THEN** the response is HTTP 403 with code `INVALID_CREDENTIALS`, the user and all their data still exist, and the session stays valid

#### Scenario: OAuth user confirms with the exact username
- **WHEN** a Google user with username `frank` sends `{"confirm": "frank"}`
- **THEN** the response is HTTP 204 and the user row no longer exists

#### Scenario: OAuth user mistypes the username
- **WHEN** a Google user with username `frank` sends `{"confirm": "Frank"}`
- **THEN** the response is HTTP 422 with code `CONFIRMATION_MISMATCH` and nothing is deleted

#### Scenario: Missing body
- **WHEN** any user sends `DELETE /api/v1/users/me` without a body
- **THEN** the response is HTTP 422 and nothing is deleted

#### Scenario: Personal access token
- **WHEN** a client calls `DELETE /api/v1/users/me` with a PAT as bearer token
- **THEN** the response is HTTP 401 and nothing is deleted

### Requirement: Complete Data Removal
A successful self-deletion SHALL remove the user and all user-owned rows (portfolios, trading accounts, trades, executions, raw transactions, notes, playbooks, check-ins, taxonomies, annotation definitions, saved filters and views, corporate actions, market indexes, settings and personal access tokens) in one transaction. After the commit, the system SHALL attempt to delete all object-storage files under `daily-checkins/<user_id>/`, `trades/<user_id>/` and `playbooks/<user_id>/`. A storage failure SHALL be logged and SHALL NOT fail the request or restore any data.

#### Scenario: Owned data is gone
- **WHEN** a user with two portfolios, trades, a playbook and a PAT deletes their account
- **THEN** no row referencing their user id remains in any table and their PAT is rejected with HTTP 401

#### Scenario: Storage unavailable
- **WHEN** the database commit succeeds but object storage returns an error during the purge
- **THEN** the response is still HTTP 204 and a warning with the user id is logged

#### Scenario: Other users unaffected
- **WHEN** user A deletes their account
- **THEN** user B's rows and files are unchanged

### Requirement: Session Termination
A successful self-deletion SHALL clear the `refresh_token` cookie in the 204 response. Any access token or refresh token issued to the deleted user SHALL be rejected afterwards.

#### Scenario: Cookie cleared
- **WHEN** the deletion succeeds
- **THEN** the response contains a `Set-Cookie` that expires `refresh_token` for path `/`

#### Scenario: Stale access token
- **WHEN** another browser tab uses an access token of the deleted user
- **THEN** the API answers HTTP 401 and the token refresh also fails

### Requirement: Deletion Audit Trail
The system SHALL emit the audit event `user.deleted` after a successful deletion and `user.delete_rejected` after a rejected confirmation. Both SHALL contain the user id, provider and status code, and SHALL NOT contain the email, username, password or confirmation value.

#### Scenario: Rejected attempt is audited
- **WHEN** a local user sends a wrong password
- **THEN** one `user.delete_rejected` event with status 403 and no password value is written

### Requirement: Danger Zone in Settings
Settings → General SHALL end with a card titled "Danger zone" that shows the signed-in username and sign-in method ("Password" or the provider name), states that deletion is permanent and lists what is deleted (portfolios, trading accounts, trades, journal notes, playbooks, check-ins, uploaded files, settings and API tokens), and offers a **Delete my account** button styled with the `danger` semantic tokens. The card SHALL follow `docs/DESIGN.md` (opaque surfaces, no blur, no `dark:` modifier).

#### Scenario: Card visible for every user
- **WHEN** a local or OAuth user opens `/dashboard/settings?tab=general`
- **THEN** the Danger zone card is the last card on the page

### Requirement: Deletion Confirmation Dialog
**Delete my account** SHALL open a modal dialog (`role="dialog"`, labelled by its heading) that repeats the list of deleted data and asks for the current password (local, `type="password"`, `autocomplete="current-password"`) or for the username typed exactly (OAuth, label "Type <username> to confirm", `autocomplete="off"`). The input SHALL receive focus when the dialog opens. **Permanently delete account** SHALL stay disabled while the input is empty, while an OAuth input differs from the username, and while the request is pending. Cancel and Escape SHALL close the dialog and clear the input, except while the request is pending. API errors SHALL be shown in the dialog (`role="alert"`) and SHALL keep it open.

#### Scenario: OAuth button enables only on exact match
- **WHEN** a Google user `frank` types `fran`
- **THEN** **Permanently delete account** is disabled, and it becomes enabled after typing `frank`

#### Scenario: Wrong password stays in the dialog
- **WHEN** a local user submits a wrong password
- **THEN** the dialog stays open, shows "Incorrect password." and the user remains signed in

#### Scenario: Cancel discards input
- **WHEN** the user types a value, presses Escape and reopens the dialog
- **THEN** the input is empty

### Requirement: Post-Deletion Landing
After HTTP 204 the client SHALL clear the auth store and the query cache and replace the location with `/login?deleted=1`. The login page SHALL then show a neutral notice "Your account has been deleted." The notice SHALL not use market-signal colors and SHALL disappear on the next navigation.

#### Scenario: Landing after deletion
- **WHEN** the deletion succeeds
- **THEN** the browser shows `/login?deleted=1` with the notice, and the back button does not return to the dashboard as a signed-in user
