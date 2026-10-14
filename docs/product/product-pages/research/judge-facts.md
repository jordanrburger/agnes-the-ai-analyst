# Judge: factual accuracy, round 2

Checked against the worktree at commit `9010741966` on 2026-10-09. The check was static: route decorators, CLI definitions, switch definitions, config examples and user docs. Nothing ran against a live instance. The 22 claims in `astra-review-1.md` were not re-checked.

**Result:** 36 new claims checked. 31 are CORRECT. 4 are WRONG. 1 is technically correct but incomplete. Separately, 4 statements promise more than the code guarantees.

## Claims

| # | Page | Claim (quote) | Verdict | Evidence | Correction |
|---|---|---|---|---|---|
| 1 | P0 | "Ask in plain language in the web chat or Slack, attach files, invite colleagues into the conversation." | WRONG | The web chat has no Invite control; co-drive is API-only (P1 "What's next" says so). Route: `app/api/chat_copresence.py:112` | Drop "invite colleagues", or say "invite colleagues through the API (web button not yet available)". |
| 2 | P0 | Badge table: "**Admin turns on** — Shipped, off by default. An admin turns it on for the instance." Used for Artifacts and Data apps. | WRONG for those two pages | `app/switches.py:524` (`data_apps`) and `:568` (`artifacts`) are `editable=False`. Only the operator can turn them on, via `instance.yaml` plus a restart. | Add a badge such as "Operator sets up", or define "Admin turns on" so it covers operator-only switches. |
| 3 | P1 | `POST /api/v1/agents/<slug>/sessions` returns "201 {"session_id": …}" | CORRECT | `app/api/agent_sessions.py:503,552` | — |
| 4 | P1 | Messages body `{"input": …}`; errors `429 concurrency_cap` (body lists sessions), `409 turn_in_flight`, `503 chat_disabled` | CORRECT | `app/api/agent_sessions.py:290-291,876,881,946`; `app/api/agent_runtime.py:179-186` | The code sits under `detail` (`{"detail": {"code": …}}`), not at the top level. |
| 5 | P1 | Stream "starting with `RUN_STARTED`, then `TEXT_MESSAGE_CONTENT` … ending with `RUN_FINISHED`" | CORRECT | `app/api/agent_sse.py:76,89,91,185` | A run can also end with `RUN_ERROR`. |
| 6 | P1 | `agnes agent voice-settings <agent-slug> --enabled --language cs` | CORRECT | `cli/commands/agent.py:2492-2498` | — |
| 7 | P1 | "the invitee joins over `/api/chat/sessions/{id}/join`" | CORRECT, incomplete | It is a WebSocket that needs a ticket from `POST /api/chat/{id}/join-ticket` first: `app/api/chat.py:3760`, `app/api/chat_copresence.py:184,221` | Name the join-ticket step. |
| 8 | P2 | `/api/query` returns "`columns`, `rows`, `row_count`, `truncated`, and `bytes_scanned` … `bytes_scanned_basis: "dry_run"` … `row_scope`" | CORRECT | `app/api/query.py:750-767,2498-2500` | — |
| 9 | P2 | `remote_scan_too_large` detail has `scan_bytes`, `limit_bytes`, `tables`, `suggestion` | CORRECT | `app/api/query.py:5591-5600` | The detail also carries `view_targets`. |
| 10 | P2 | `agnes admin update-table invoices --policy @policy.sql --policy-note …`; `table-policy preview invoices --as …` | CORRECT | `cli/commands/admin.py:896-910,1116-1129` | — |
| 11 | P2 | `agnes admin connection mode <connection_id> passthrough` | CORRECT | `cli/commands/admin_connection.py:506-509` | — |
| 12 | P2 | `GET /api/me/effective-access`; MCP `effective_access` | CORRECT | `app/api/access.py:2521-2525`; `app/api/mcp/foundation_tools.py:4055` | — |
| 13 | P3 | `POST /api/semantic-models/validate-query`; no model → `{"available": false, "error": "no_semantic_model", …}`; keys include `post_execution_checks`, `locally_executable` | CORRECT | `app/api/semantic_models.py:1589-1590,1598,1617-1619` | — |
| 14 | P3 | CLI prints `VALID`/`INVALID`, or "No semantic model is available to validate against." | CORRECT | `cli/commands/semantic_model.py:343,346` | — |
| 15 | P3 | `agnes admin semantic coverage`; `source add --kind git --name … --repo-url … --ref main --glob …` | CORRECT | `cli/commands/admin_semantic.py:387-401,578-580,660-663` | — |
| 16 | P3 | "All sources refresh on one schedule (every six hours by default)"; adapter contract `extract(config) -> list[str]` | CORRECT | `services/scheduler/__main__.py:230`; `src/semantic/adapters/__init__.py:34-35` | — |
| 17 | P4 | Prerequisite: "`export AGNES_TOKEN=$(agnes auth token create --name docs --raw)`" | WRONG | `POST /auth/tokens` needs an interactive session (`app/api/tokens.py:211-214`, `app/auth/dependencies.py:713-725`). `agnes auth login` stores a `typ=pat` token (`app/api/cli_auth.py:232-258`), so the command returns `403 interactive_session_required`. The T page says the same. | "Create a personal access token at `/me/profile` → Personal Authentication Tokens and export it as `AGNES_TOKEN`." |
| 18 | P4 | `GET /api/collections/search?q=&k=&corpus_id=`; empty result carries `searched_collections` and `hint`; `422 search_query_too_broad` | CORRECT | `app/api/collections.py:454-460,472,510-519,541` | — |
| 19 | P4 | "`POST /api/admin/memory-mining/run`"; "`POST /api/graph/ingest` (scheduler token or admin)" | CORRECT | `app/api/memory_mining.py:10,83`; `app/api/graph.py:704-706` | — |
| 20 | P5 | Schedules: "up to 20 per agent" | CORRECT | `app/api/agent_schedules.py:69,288-292` | — |
| 21 | P5 | Queued run "still waiting 15 minutes … fails with `start_deadline_passed` (an admin can change the deadline in Server configuration)" | CORRECT | `app/chat/agent_start_deadline.py:16`; `app/api/admin.py:1586`; `app/web/templates/admin_server_config.html:1312` (default 900 s) | — |
| 22 | P5 | Request body `input`, `background`, `timeout_s`, `metadata`, `response_format`, `mandate`; `200` with `answer`, `session_id`, `response_id`, `usage`; `202` with `job_id` (and usually `run_id`) | CORRECT | `app/api/agent_runtime.py:236-249,929-945,1077-1083` | — |
| 23 | P5 | Errors `403 agent_pat_wrong_agent`, `403 chat_access_denied`, `403 agent_not_selected_mode` | CORRECT | `app/api/agent_runtime.py:304,311`; `app/api/agents_admin.py:1494-1500` | — |
| 24 | P5 | `agnes agent schedule add … --name … --schedule "cron 0 7 * * 1-5" --prompt …`; `agnes agent token <slug> --name …`; a new agent's scope is "fully selected (the default)" | CORRECT | `cli/commands/agent.py:629-632,2161-2170`; `app/api/agents_admin.py:758-774` | — |
| 25 | P5 | Setup table: `agent_profiles` on, operator-only; `agent_inbound_triggers` off, operator-only; `agent_job_durable_runs`, `agent_run_cancel`, `voice_calls` off and admin-editable | CORRECT | `app/switches.py:926,945` and the matching switch definitions | — |
| 26 | P6 | `agnes artifact create` prints `id=<id> title='Q3 review' head_version=1`; `update` prints `v2 — live` | CORRECT | `cli/commands/artifact.py:151,382` | — |
| 27 | P6 | "`agnes artifact share <id> --group Sales --level commenter`" | WRONG | `--group` takes a group id or `everyone` (`cli/commands/artifact.py:1355`). The CLI sends the string unchanged as a group id (`:1428-1433`). Group ids are `uuid4().hex` (`src/repositories/user_groups_pg.py:81`). `agnes app share --group` does accept names (`cli/commands/data_apps.py:936`), so the two commands differ. | `--group <sales-group-id>` (from `agnes admin group list`). |
| 28 | P6 | `409 base_not_head` with `--base-version`/`--require-head`; at most 50 live versions, then `409 retention_full` | CORRECT | `src/artifacts/errors.py:84-92,240-247`; `src/artifacts/service.py:962`; `config/instance.yaml.example:2663` | — |
| 29 | P6 | Webhooks "up to 5 per artifact" | CORRECT | `src/artifacts/service.py:2730` | — |
| 30 | P7 | CLI output `Created: slug=regional-dashboard`, `State: running  deployed_sha=<sha>`; defaults of 3 apps per person and 30 minutes idle | CORRECT | `cli/commands/data_apps.py:482,601`; `app/api/data_apps.py:188,192` | — |
| 31 | P7 | `X-Agnes-Viewer` "valid 5 minutes"; `403 data_app_same_origin_disabled`; tables declared in `agnes-config/tables.json` | CORRECT | `app/auth/data_app_viewer.py:74`; `app/api/data_apps_proxy.py:517`; `src/data_apps/tables_service.py:353` | — |
| 32 | P7 | REST `POST /api/data-apps` `{slug, name}`, `PATCH … {"data_identity": "viewer"}`, `PUT …/tables/{table}`, `POST …/rows` | CORRECT | `app/api/data_apps.py:1500-1511,1536-1545,2058,2256`; `app/api/data_apps_tables.py:187,231` | — |
| 33 | P8 | `publish-md` prints `Published: id=… name=… version=…` and "Held for automated review"; `store status --wait` exits 0 (approved/overridden), 1 (blocked), 2 (still pending); `publish-md` publishes to everyone | CORRECT | `cli/commands/store.py:71-104,368-415`; `app/api/store.py:2612` (`access` defaults to `everyone`) | — |
| 34 | P9 | Editor token "lasts one year"; command-line sign-in "lasts 90 days"; `agnes onboard --server-url … --workspace . --client codex` | CORRECT | `app/api/mcp_connect.py:36`; `app/api/cli_auth.py:52`; `cli/commands/onboard.py:975-1013` | — |
| 35 | P10 | Preview prints "`Preview for invoices: N of M row(s) visible`"; error codes `access_policies_disabled`, `access_policy_requires_undistributed`; `group create … --description`; `grant create <group> data_package <id> --requirement required` | CORRECT | `cli/commands/admin.py:1236,1604-1606,1858-1867`; `app/api/admin.py:11964,12033` | — |
| 36 | P10 | Daily chat spend "20 USD … (applies after a restart)"; audit retention 365; `activity --since 7d --result-class denied`, `?since_minutes=` | CORRECT | `app/chat/config.py:70`; `app/api/admin.py:3040-3055`; `config/instance.yaml.example:374`; `cli/commands/admin_activity.py:138,151`; `app/api/activity.py:82` | — |

Also confirmed but not counted above:

- **P11 wallet.**
  - `wallet mandate create --agent --amount --task --expires-in-days --cap` and `--spender group:<id>` are correct (`cli/commands/wallet.py:97-110`).
  - The `mandate` object takes `amount_usd`, `task` and `per_purchase_cap_usd` (`src/wallet/mandates.py:42-45`).
  - All 8 refusal codes and the "No budget for your runs…" text exist (`src/wallet/refusals.py:62`).
  - `wallet.authorization_validity_seconds` defaults to 900 (`src/wallet/settings.py:8`).
  - `wallet` is off and admin-editable; `wallet_intent_check` is on and admin-editable.
  - `allowance set --daily --monthly` is correct (`cli/commands/admin_wallet.py:276-280`).
- **T, agent and runtime details.**
  - With agents switched off, every call returns `403 {"kind": "agent_profiles_disabled"}` (`app/auth/access.py:713-716`).
  - `timeout_s` is clamped to 1–600 with a default of 120 (`app/api/agent_runtime.py:211-213,260`).
  - The job read returns `id/status/result/error/session_id/created_at/finished_at`, and status moves `queued → in_progress → completed/failed` (`:218-223,490-498`).
  - Run ids start with `run_` (`:622`), and runs are audited as `agent.invoke` (`:523`).
  - Delegation takes `{"message": …}` (`app/api/agent_delegation.py:62-63,126`).
- **T, infrastructure.**
  - Worker lane sizes: heavy 1, light 2, agent 4, extraction 1 (clamped 1–24), interactive 2 (`app/worker/runtime.py:174-176,188,206-207,222`).
  - `deploy/caddy/Caddyfile.mtier` exists.

## A broken example

**P10 complete example (`finance-close`).** The example adds Alice only to the group `finance-close`, but the policy keeps rows only where `cost_center` equals one of her group names. Unless a cost center is literally named `finance-close`, the preview will show 0 rows, so the example contradicts its own "Expected result". The page states the assumption ("group names match the `cost_center` values"), but the commands it gives do not meet it. Fix: either add Alice to a group named after a cost center (for example `agnes admin group create CC-100`), or use a mapping-table policy.

## Statements that promise more than the code guarantees

1. **P10, "Every audit action is declared in a catalog and every route declares its audit posture, so a new endpoint cannot ship unaudited."** A route can declare `exempt:<reason>` and is then deliberately never audited (`src/audit_posture.py:26-32`). The guard makes an unaudited route deliberate and visible; it does not prevent one. Rewrite: "…so a new endpoint cannot ship without an explicit audit decision."
2. **P10, "SharePoint folders marked "anonymize" have names, emails, phone numbers, IBANs and Czech birth numbers replaced before storage."**
   - Emails, IBANs, national ids and phone numbers are matched by shape.
   - Names and companies are replaced only when the entity detector finds them (`src/anonymization.py:1-40`, step 5), so a missed name is stored in clear text.
   - Rewrite: "…are pseudonymized before storage; names depend on automatic detection and can be missed."
3. **P0, "invite colleagues into the conversation."** This presents an API-only feature as part of the web chat (claim 1).
4. **P0 and P2, "the agent cannot query it for him either" / shared-agent wording.** This was already raised as finding 1 of `astra-review-1.md`, and the P2 scenario still says it. A colleague who uses a shared agent works with the owner's access, so he can reach the Sales table through that agent. Make sure the earlier fix also reached the P2 scenario.

## WRONG items

1. **P0:** "invite colleagues into the conversation". The web chat has no invite; it is API-only.
2. **P0:** "Admin turns on" is defined as admin-enabled, but Artifacts and Data apps are operator-only (`editable=False`).
3. **P4:** `agnes auth token create --name docs --raw` fails with `403 interactive_session_required` from a CLI login. Create the token in the browser instead.
4. **P6:** `agnes artifact share <id> --group Sales` needs a group id, not the name "Sales".
