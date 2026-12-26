## 1. Basis

- [x] 1.1 Archive `add-mcp-trade-editing`, so that its requirements are in `openspec/specs`

## 2. Permissions

- [x] 2.1 Migration for `scopes` and `account_ids`, marked hash for created and edited tokens; test what existing tokens get, that 1.28.1 can store no new token, that the lookup of 1.28.1 does not find a marked token, and that the downgrade revokes these
- [x] 2.2 Permission list with labels, dependencies and the default in one backend module; validation in the token schema. The presets and descriptions of the dialog are in one frontend module
- [x] 2.3 Assign a permission and hints to every tool, filter list and call by the permission; test every tool with and without it on both transports
- [x] 2.4 `PATCH /settings/tokens/{id}` as partial update with row lock, also for revoking, and audit entry; test all scenarios including both at once

## 3. Account limit

- [x] 3.1 Session filter for the five models in select, update, delete, alias and later loading; `list_portfolios`; tie legacy streams to the token
- [x] 3.2 Test every tool that takes or returns trades, notes, legs or accounts with an id outside the limit and compare the answer with an unknown id; a deleted account
- [x] 3.3 Check given ids, then work without the filter in the four tools of D4; test that results with and without a limit are the same, also with a leg without an account
- [x] 3.4 Refusal of `update_taxonomy` without numbers

## 4. New tools

- [x] 4.1 Check for a running import in `BrokerService`, as an option and without waiting for the lock; test a second call in each phase against the database, and that the web UI behaves as before
- [x] 4.2 `import_from_broker` with audit, and the new fields and account types in `list_accounts`; test all scenarios with a simulated broker, including an error that contains access data; test a disconnecting client against a running uvicorn, because the test client cancels the request itself
- [x] 4.3 `get_performance_report` with the breakdown query; test that the key figures equal the reporting API and the breakdowns add up, that the empty account list never reaches the service, and the scenario with the cache switched on

## 5. Settings

- [x] 5.1 Regenerate the API client; one dialog for creating and editing with presets, permissions, accounts and deleted accounts
- [x] 5.2 Token list with permissions, accounts and "Edit"; Jest tests; check in the browser in dark and light, and on a phone width

## 6. Docs and checks

- [x] 6.1 Update the MCP guide, help text, README and changelog, including the notes on the rollout and on returning to 1.28.1
- [x] 6.2 Run ruff, `mypy --strict`, the full backend suite, migration up and down, and frontend lint, types and tests
- [x] 6.3 Independent review of permissions, account limit and speed before the commit
