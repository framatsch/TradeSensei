## Context

- `DELETE /api/v1/users/me` (`app/api/v1/users.py`) calls `UserService.delete_user()` → `UserRepository.delete()`. All user-owned tables cascade on `users.id`, so a single delete removes portfolios, trading accounts, trades, executions, notes, playbooks, check-ins, taxonomies, filters, settings and PATs.
- The endpoint authenticates with the JWT dependency `get_current_user`. PATs (`get_current_user_from_pat`) cannot reach it. No further confirmation is required.
- Object-storage files live under `daily-checkins/<user_id>/`, `trades/<user_id>/` and `playbooks/<user_id>/` (`StorageService._generate_upload_url`). Today they are orphaned when a user is deleted.
- The frontend has no self-deletion UI. `hooks/useAuth.ts` owns session state. `lib/apiInterceptors.ts` treats any **401** as an expired session (silent refresh, then logout).
- User model: `provider` is `"local"` or an OAuth provider (`"google"`, OIDC), and `hashed_password` is `NULL` for OAuth-only users.
- Reference implementation: VisioTrade `DELETE /api/v1/auth/me` with `DeleteAccountRequest { password?, confirm? }` and the Account pane's Danger Zone dialog.

## Goals / Non-Goals

**Goals:**
- Require proof of intent and, for local users, proof of knowledge before deletion.
- Keep the request/response contract and the UI flow identical to VisioTrade, apart from the documented status-code difference.
- Leave no session (refresh cookie, local auth store, query cache) and no stored files behind.

**Non-Goals:**
- OAuth re-authentication (`prompt=login`, `auth_time` checks). The user decided that the typed username is enough.
- Rate limiting or throttling. TradeSensei has no login throttle today, and adding one is a separate change.
- Soft delete, grace period, data export before deletion, or admin deletion of other users.
- Changing the trading-account Danger Zone (`account-management`).

## Decisions

1. **Body on `DELETE`, same schema as VisioTrade.** `DeleteAccountRequest(password: str | None, confirm: str | None)`, both optional, with max lengths 1024 and 50 (the username column length). The service picks the rule from `user.provider` and ignores the field that does not apply. *Alternative:* `POST /users/me/delete`. Rejected because VisioTrade already uses `DELETE` with a body, and FastAPI and the generated client both support it.

2. **Wrong password → 403, not 401.** In TradeSensei a 401 means "session expired" and triggers refresh and logout in the interceptor, which would throw the user out of the dialog. 403 `INVALID_CREDENTIALS` keeps the session and lets the dialog show the error. VisioTrade returns 401 because its session client tells that code apart. This is the only intentional contract difference, and it is documented in both apps.

3. **OAuth mismatch → 422 `CONFIRMATION_MISMATCH`.** It is a validation failure, not an authentication failure. A missing body or a missing field for the user's provider is also 422 (Pydantic or domain validation).

4. **Constant-time comparison.** Compare the password with `verify_password` (bcrypt). Compare the username with `hmac.compare_digest`, case-sensitive and exact, with no trimming, the same as VisioTrade.

5. **Service owns the transaction. Storage purge runs after commit.** `UserService.delete_user(user, data)` verifies, writes the audit event, deletes and commits. Only after a successful commit does it call `StorageService.purge_user_objects(user_id)`. That method lists and batch-deletes (`delete_objects`, 1000 keys per call) the three per-user prefixes. Any S3 error is logged at `warning` and swallowed. *Alternative:* purge before commit. Rejected because a failed DB commit would lose the files while the account still exists.

6. **Session termination.** The endpoint's 204 response calls `delete_cookie("refresh_token", path="/")`, with the same attributes as logout. Outstanding access tokens fail on their next use because `get_current_user` no longer finds the user, so no token-version bump is needed. The frontend calls the existing local logout routine (`useAuthStore.logout()` + `queryClient.clear()`) and then `router.replace("/login?deleted=1")`.

7. **UI placement: end of Settings → General.** TradeSensei has no separate profile tab, and "Account" already means trading account in this app, so a new "Account" tab would be confusing. The card is titled **Danger zone** and shows the signed-in username and sign-in method, a list of what is deleted, and the **Delete my account** button. The dialog reuses the existing modal pattern (`panel-float`, opaque, no blur, per `docs/DESIGN.md`) and puts focus on the input when it opens. Escape and Cancel close the dialog while no request is running. The destructive button uses the `danger` semantic tokens. Amber CTA styling is not used, because this is not a primary action.

8. **Expose `provider` on `UserRead`.** The UI must know whether to ask for a password or a typed username, and which sign-in method to show in the Danger zone. `UserRead` did not carry `provider`, so it gains `provider: str` (default `"local"`; additive, no secret). The frontend treats a missing value as `"local"`. *Alternative:* a separate endpoint. Rejected as heavier than one extra field.

9. **Audit.** After a successful commit, `AuditEventService.create_audit_event(action="user.deleted", resource_type="user", resource_id=<id>, email=None, status_code=204, …)` writes a structured JSON event to stdout. Audit events are log lines, not DB rows, so the cascade cannot remove them. Failed confirmations emit `user.delete_rejected` with status 403/422, which makes repeated password guessing visible in Grafana.

## Risks / Trade-offs

- [Breaking API change for scripted callers] → No known consumers. CHANGELOG entry under **Changed** with a migration note, and the OpenAPI spec documents the body.
- [No brute-force protection on the password check] → Requires a valid access JWT, so it is no weaker than `/auth/token`, which is also unthrottled. Tracked as a non-goal.
- [Storage purge can leave orphans if S3 is down] → Best effort with a warning log. The objects are unreachable anyway, because presigned GETs require DB rows. An operator can delete `<prefix><user_id>/` by hand.
- [Typed username is only intent confirmation for OAuth users] → Accepted by the user. A stolen JWT plus the visible username is enough. Documented in `docs/authentication.md`.
- [Multiple open tabs] → Other tabs hit 401 on the next request, the refresh fails, and the interceptor logs them out.

## Migration Plan

No schema migration. Deploy the backend and frontend together. If the frontend is not deployed yet, the endpoint is only reachable through the API. Rollback: revert both. Data deleted in between cannot be restored, which is the intended behaviour.

## Open Questions

None. The OAuth confirmation method was decided on 2026-12-02 (typed username, no re-auth).
