# Admin rights in a chat: delegation with server-side approval — v1 implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin's own web chat makes admin writes with a delegated share of the admin's rights. Each write falls into a category whose admin-configured policy is `allow` (run at once, visibly), `ask` (held for a server card the person decides in their browser) or `deny`. A fixed core stays closed whatever the configuration, and untrusted content read by the conversation turns `allow` into `ask`.

**Architecture:**
- One pure-ASGI middleware just inside `AdminGateClosedMiddleware` classifies every eligible chat write: fixed deny, an admin route with a category, an opt-in ordinary route, or pass. It then evaluates the live policy, the conversation's taint, the value check and the own-reach floor.
  - `allow` runs in place with the gate opened for that one request, writes a trace row and notifies.
  - `ask` is held in Postgres and replayed after a browser decision.
- An observer at the broker's model legs classifies every tool result the model reads as trusted or untrusted. It records the taint and the hashes of outside values.

**Tech Stack:** FastAPI/Starlette ASGI, SQLAlchemy + Alembic (Postgres only), httpx (`ASGITransport`, `MockTransport`), the coordination backend, Typer, React + AIKit (`@keboola/design`), vitest.

**Spec:** [`docs/superpowers/specs/2026-11-19-chat-admin-write-approval-design.md`](../specs/2026-11-19-chat-admin-write-approval-design.md) at `591a151aa1`. Read §1, §5, §7, §8, §9 and §10 with this plan. §10 is binding and holds no open questions.

**Branch and PR:**
- Branch `zs/teag-2262-chat-admin-write-approval`, worktree `.worktrees/teag-2262-admin-writes`, stacked on draft PR #7803 (base `zs/teag-2262-admin-rights-in-chat`).
- The PR is a draft with `Tracker: Linear TEAG-2262` and the footer `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Stage explicit paths only. Never `git add -A`, never a bare `git stash`, never create a `.venv`.

**Scope:** v1 only (spec §1 and §9 v1). v2 is out of this plan; see "Follow-ups (v2)" at the end.

## Global Constraints

- **Code style.** No comments, `TODO`s or commented-out code on added or changed lines; the why goes in the PR body (rule 2).
- **State.** New state is Postgres-only:
  - one Alembic revision creating three tables, `chat_admin_changes`, `chat_outside_content` and `chat_outside_values`;
  - the repositories `src/repositories/chat_admin_changes_pg.py` and `src/repositories/chat_outside_content_pg.py`;
  - DuckDB has no admin changes, because eligibility requires `use_pg()` (rule 4).
- **Configuration.** No environment variables (rule 5).
  - The policy is 14 live `Switch(purpose="config", kind="select", options=("allow", "ask", "deny"))` entries under `chat_admin_policy.<category>`.
  - The trust list is the live `chat_admin_trust` section.
  - The `ask` expiry is `chat.approval_timeout_seconds` (default 300 s), read through `app.chat.tool_runtime.chat_config()`.
  - The limits are constants.
- **Rollout switch**, verbatim from spec §6: `Switch(name="chat_admin_writes", purpose="rollout", default=False, issue=<this PR's number>, introduced=<the day it is added>, config_keys=("features", "chat_admin_writes"), env_var="", kind="bool", effect="live", category="product", editable=True)`.
  - It requires `chat_admin_reads` and `chat_broker_admin_reads`.
  - Turning it on is refused while `data_apps.allow_same_origin` is on, and a request arriving while both are on is refused.
  - It stays out of the remote sweep.
- **Categories and defaults**, verbatim from spec §5.2:
  - `allow`: `data_apps`, `tables`, `jobs_routine`, `knowledge`, `semantic`.
  - `ask`: `other_peoples_content`, `ownership_transfers`, `authority_graph`, `accounts`, `secrets_and_sign_in`, `instance_config`, `audit_trail`, `deletes_and_purges`, `other_admin`.
- **Fixed deny core**, which no policy opens:
  1. break-glass super-admin: every route behind `require_transcript_access` or `require_audit_log_access`, and `require_super_admin` while super-admin mode is on;
  2. durable credentials: every route behind `require_session_token`;
  3. person-only actions: every route behind `require_human_credential` or `require_own_person_credential`;
  4. no self-escalation: writes to `chat_admin_policy.*`, `chat_admin_trust.*`, `features.chat_admin_writes`, `features.chat_admin_reads`, `chat.broker_admin_reads` and `data_apps.allow_same_origin`.
- **`ask` floor:** a tainted conversation, an outside value, or a change that widens the calling chat's own reach is never `allow`.
- **Evaluation order:** deny → ask → allow. The most restrictive answer wins.
- **Refusal wording, verbatim:**
  - fixed: "This cannot be done from a chat. Make the change yourself in the web app."
  - policy: "Your administrator does not let a chat make `<category>` changes. Make the change yourself in the web app."
- **Trust defaults:**

  | Key | Default |
  |---|---|
  | `trusted_connectors` | `[]` |
  | `mail_connectors` | `[]` |
  | `trusted_email_domains` | the sign-in domains (`get_allowed_domains()`) |
  | `trusted_web_prefixes` | `[]` |

- **Value check:**
  - It records only 8-byte truncated SHA-256 hashes, of at most the first 256 KiB of each untrusted result, at most 20,000 rows per conversation.
  - Reaching the cap fails closed.
  - Identifiers are 6 to 200 characters of `[A-Za-z0-9_.\-:/]` with at least one non-letter.
  - The person's own typed values are exempt, checked by a bounded search of at most 50 candidates.
- **Clearing:** **I have checked the content** is `POST /api/chat/sessions/{chat_id}/outside-content/clear`, browser-only. It clears the taint, never the values. `clear_context` clears both; compaction clears neither.
- **`allow` trace:**
  - a `chat_admin_changes` row (state `executed` or `failed`, no stored body);
  - a `chat.admin_change.run` audit row with `policy=allow`;
  - `params.admin_change_id` and `params.chat_session_id` on the route's own domain rows;
  - an `admin_change_done` frame;
  - one notification per turn ("Your chat made N admin changes");
  - the person's list of admin changes.
- **`ask` limits** (constants):
  - at most 3 pending per conversation and 10 per person, and at most 20 cards per conversation per hour;
  - a digest declined in the last 10 minutes is refused; 3 declines in a conversation pause `ask` there for 30 minutes;
  - bodies of at most 64 KiB, JSON or empty;
  - a stored result of at most 1 MiB, purged 1 hour after the terminal state;
  - a stale `approved` row becomes `failed` with `outcome_unknown` after 5 minutes;
  - the replay credential lives 60 s; the replay times out after 120 s.
- **Names:**
  - header `X-Agnes-Admin-Change: <id>`
  - replay claim and request-state mark `admin_change`
  - frames `admin_change_request`, `admin_change_resolved`, `admin_change_done`, `outside_content`
  - audit actions `chat.admin_change.{run,request,approve,decline,expire,refuse,read}` and `chat.outside_content.{taint,clear}`
  - glossary terms from spec §4
  - changelog fragment `changelog.d/teag-2262-chat-admin-delegation.md`
  - ADR `docs/adr/0019-chat-admin-delegation.md`
- **Out of scope:** Kai engine chats. v1 eligibility is `is_own_web_chat` only.
- **Tests are the exception (rule 13).** Each new test names its exception in the PR body: basic coverage of the new feature, exception 2 (security), exception 3 (concurrency or non-obvious logic) or exception 5 (sweep guard). API tests use `shared_app`, `seeded_app` or `seeded_app_both`. Web tests make no copy or markup assertions.
- **Pace (CLAUDE.local combined mode):**
  - Per task, run only the test files the task touches, plus `ruff`. Web tasks run `tsc`, `vitest` on the touched paths, `eslint` and `oxfmt`.
  - Only logic tasks get a per-task review; they are marked.
  - One local gate for the whole branch (Task 16) runs before the first code push.

## Corrections to the design found against the code

These are decided here, and every task follows them. Items 1–9 carry over from the first plan; items 10–21 are new against the final design.

1. **The header never reaches the in-sandbox CLI.**
   - `broker._to_response` forwards only `retry-after` and `anthropic-ratelimit-*` (`app/api/broker.py:511`).
   - The relay writes only `Content-Type`, `x-should-retry` and `x-agnes-budget-refusal` (`app/chat/relay.py:451-466`).
   - So the CLI recognises `ask` by `202` plus the body `status == "admin_change_pending"`. The broker (Task 9) and the relay (Task 14) also forward the header, for scripts.
2. **Exact keys, not globs.** With `path_template_glob` rules, a new route under an existing prefix silently inherits a category. The table instead uses exact `"METHOD /template"` keys, as `src/audit_posture.py` does.
   - Measured on this branch: 434 admin-gated mutating (method, path) pairs.
   - About 50 of them are always fixed: transcript access (33), audit-log access (2), `require_admin_all_surface` (9), `require_session_token` (4), `require_human_credential` (3).
   - The 81 `require_super_admin` and 4 `require_super_admin_not_agent_token` routes are fixed only while super-admin mode is on, so they need a category too.
3. **Fixed core 3 is wider than its dependency names.** `_refuse_sandbox` is also called from inside other dependencies, for example `person_agent_credential` in `app/auth/agent_management.py:62`. The classifier and the guard therefore scan the source of the endpoint and of every dependency callable for `_refuse_sandbox(` and `person_agent_credential(`.
4. **The middleware answers fixed deny, not the route.** A route's own refusal cannot carry the fixed wording without rewriting its response. For an eligible request the middleware answers 403 with the spec wording, and the route never runs.
5. **The broker keeps today's refusal for sessions that are not eligible.** It replays an admin-route write on the `main` ticket only when `chat_admin_writes_session_eligible(session_id, user_id)` holds. That keeps test 11's "today's 403".
6. **The withheld note sits in `can_access` and `require_admin`, not in `elevation_paused`.** `elevation_paused` does not know the resource type, and `require_admin` refuses on `user["admin_gate_closed"]` before `is_user_admin` runs. `app/auth/elevation.py` does not change (spec §5.1.1 and §9 task 4 list it).
7. **The card cannot compose `QuickApprovalFrame` or `ApprovalDecisionView`** (spec §5.7). `QuickApprovalFrame` always arms keyboard quick-approve through `useQuickCardFocus`, and `ApprovalDecisionView` is typed to `ApprovalCard`. Build the card from `ChatCardEyebrow`, AIKit `ToolCallApproval`, `FactList`, `DetailsToggle` and `CodeBlock`; the non-quick branch of `ApprovalDecisionView` is the model.
8. **Execution runs in FastAPI `BackgroundTasks`**, not in a self-tracked task (spec §5.7 step 1). A bare asyncio task dies with `TestClient`'s per-request portal, and the shared test client refuses a lifespan. The 5-minute reaper covers a crash.
9. **Migration base, sweep and helpers.**
   - The revision was written as `0587_chat_admin_changes` on `0586_session_analysis_snapshots` and renumbered with `scripts/dev/renumber_migration.py` each time the branch took `main`; it is now `0663_chat_admin_changes` on the head of `main` it last took (`migrations/HEAD` names the revision, its `down_revision` names the parent), with repairs for the earlier ids in `migrations/renumbered/`.
   - The expiry, reap and purge sweep piggybacks on the hourly `jobs-prune` (`app/worker/kinds_jobs_prune.py`).
   - No public key-based masker exists (`src/secret_masking.py::_is_credential_name` is private), so add `mask_credential_fields`.
10. **The protected configuration is keys, not sections** (spec §5.2, fixed core 4).
    - `features` and `chat` hold hundreds of unrelated switches. `chat_broker_admin_reads` lives at `chat.broker_admin_reads`.
    - `POST /api/admin/server-config` validates only section names and then deep-merges (`app/switches.py:57-70`).
    - The classifier and the config service therefore check key paths: `("chat_admin_policy",)`, `("chat_admin_trust",)`, `("features", "chat_admin_writes")`, `("features", "chat_admin_reads")`, `("chat", "broker_admin_reads")`, `("data_apps", "allow_same_origin")` (that section is already locked) and, per item 11, `("auth", "allowed_domain")`.
11. **The trust default is a self-escalation path.**
    - `trusted_email_domains` defaults to the sign-in domains (`auth.allowed_domain`).
    - That key is writable through `POST /api/admin/server-config` and through `POST /api/admin/configure` (`allowed_domain`).
    - A chat at `allow` for `instance_config` or `secrets_and_sign_in` could add an attacker's domain and make its mail trusted. So `auth.allowed_domain` joins the protected keys.
    - In the same spirit, a write to an MCP source whose id is in `trusted_connectors` joins the `ask` floor, because repointing a trusted connector widens trust.
12. **`lock_reason` is static.** `Switch.lock_reason` and `editable` cannot express "locked while another setting is on" (spec §6). Use a server-config validator, the `_validate_chat_main` pattern in `app/api/admin.py:1167`, plus the runtime eligibility refusal and the layout help text.
13. **Three wire formats, and Copilot's own tool names.**
    - The broker carries Anthropic Messages (`/anthropic`) and, for Copilot, both OpenAI Chat Completions and OpenAI Responses (`app/api/broker_openai.py`), not two formats.
    - Copilot's wire names differ:
      - built-in tools are lowercase (`bash`, `view_image`, `task`, `skill`, `ask_user`, `tool_search_tool`, `agnes_tools_search`, `agnes_background_run`, `agnes_background_update`, the plan tools; `copilot_runtime._NATIVE_TOOLS`);
      - foundation tools are `agnes-foundation-<tool>` (`copilot_lazy_tools.PREFIX`);
      - other MCP tools are `<server>-<tool>`.
    - Copilot has no fetch tool.
    - Without canonicalising these names, every Copilot chat would taint at its first local tool call (fail closed).
14. **No cross-process `tool_use_id` tracking.** The API runs several workers. The observer reads only the trailing tool results of each completion request (after the last assistant message): those are always the new ones, because each request resends the full history. A per-process LRU of seen ids skips repeats.
15. **The hook's host parser is a sandbox script.** `_catalogued_urls` and `_bare_hosts` live in `app/initial_workspace_default/.claude/hooks/pre_tool_use.py`, which reads env at import. Load that file once with `importlib.util.spec_from_file_location` from the packaged default, with no copy and no template change, which would reach every sandbox.
16. **`require_admin_all_surface` routes are fixed deny (`data_surface`).** "Unchanged" in the spec means they always 403 on a `stack` credential, so categorising them would only produce cards that fail.
17. **Job categories live in the categories module.** The 126 `JobKind(...)` registrations span about 40 `app/worker/kinds_*.py` files, so a `chat_category` field on each (spec §5.2) would be a wide merge magnet. A `JOB_KIND_CATEGORIES` dict in `src/chat_admin_categories.py`, with the same guard (every registered kind present, no stale entry), gives the same guarantee.
18. **Attribution must not depend on the broker replay.** `apply_broker_replay_attribution` enriches only inside `broker_replay`, and foundation self-calls never set it. A separate contextvar, `admin_change_attribution(id, session_id)`, adds `params.admin_change_id` and `params.chat_session_id` on every path.
19. **`other_peoples_content` has no route in v1.** The only opt-in ordinary route in the spec is `POST /api/data-apps`, which is `data_apps`. The category ships as a setting with no route; candidate opt-ins go in the PR body for the owner.
20. **Trigger-origin taint is unreachable in v1** (spec §9 task 6). Triggers start agent sessions, and those become eligible only in v2. It moves to the v2 follow-ups.
21. **The extra pieces the spec leaves open.**
    - **One notification per turn:** `publish_notification(..., reopen=True)` toasts on every call. The first change of a turn publishes; later changes update only the inbox row (`record_in_inbox(..., reopen=True)`).
    - **Fail closed at the value cap:** a sentinel row `(session_id, 0x00…00, kind="cap")` makes every extracted value a hit with one primary-key lookup.
    - **Fixed-core labels:** the decision and clearing routes use `require_session_token` as specified; the spec calls them fixed core 3, but they are core 2, and both are refused.
    - **A sixth guard check moves:** check 6 (tool content origins) belongs to Task 5, whose decorator it inspects.
    - **A new guard check:** every listed admin write tool has a category set (`ADMIN_WRITE_TOOL_CATEGORIES`).
    - **The banner's live state:** it needs an `outside_content` frame and a read route.

## Review Focus

1. **A Copilot conversation uses only local tools** (`view_image`, `bash` against the relay, `task`). Expect no taint, so `allow` still runs at once. Test: Task 5 `test_copilot_wire_names_classify_like_claude`.
2. **Super-admin mode flips while the app runs.** Expect `require_super_admin` routes to be fixed deny with the mode on and categorised with it off, on the next request and without a restart. Test: Task 1 `test_super_admin_routes_follow_the_live_mode`.
3. **One server-config patch mixes a protected key and an ordinary key.** Expect the whole patch refused as fixed deny, nothing partially applied. Test: Task 9 `test_a_config_patch_touching_a_protected_key_is_refused_whole`.
4. **Run is clicked twice, or in two tabs.** Expect one run and a 409 on the second click. Test: Task 11 `test_a_second_run_click_is_refused_and_nothing_runs_twice` (plus Task 3's repository race).
5. **The person clears the conversation's context after untrusted reads.** Expect both the taint and the value records gone, and an `allow` running at once afterwards. Test: Task 12 `test_clear_context_resets_taint_and_values`.

---

## Shared commands

Run from the worktree root. If the scratchpad interpreter is gone, use `.venv/bin/python`, the symlinked main venv.

```bash
cd /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.worktrees/teag-2262-admin-writes
export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"
PY=/private/tmp/claude-501/-Users-zdeneksrotyr-Sources-VsCode-component-factory-tmp-oss--claude-worktrees-grpn-okta-finish-dd51a3/4615701f-773f-488b-b677-21c84bbd3800/scratchpad/venv/bin/python
T="AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -m pytest -q -p no:cacheprovider -n 4"
```

- Run a test set as `eval "$T <files>"`. `PYTHONPATH=$PWD` is required.
- In zsh, split a file list held in a variable with `${=FILES}`.
- Lint each task with `.venv/bin/ruff check <py files> && .venv/bin/ruff format <py files>`.

Web checks and type generation, without a fresh install:

```bash
ln -s /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.claude/worktrees/bold-taussig-62854f/web/node_modules web/node_modules
cd web && ./node_modules/.bin/tsr generate && ./node_modules/.bin/tsc --noEmit -p . && ./node_modules/.bin/vitest run <files> && ./node_modules/.bin/eslint <files> --max-warnings=0 && ./node_modules/.bin/oxfmt --check <files>
cd .. && rm web/node_modules   # before every commit
```

## Waves (parallel groups, disjoint files)

| Wave | Tasks | Why it waits for the previous wave |
|---|---|---|
| A | 2 Settings (M), 3 Persistence (M), 4 Authorization primitives (M), 6 Value extraction (M) | Starts first; no dependencies. Task 3 is the only task that touches `migrations/` |
| B | 1 Categories and guard (L), 5 Source classification (M) | 1 needs the categories and protected keys from 2; 5 needs the trust accessor from 2 |
| C | 7 Model-boundary observer (L), 8 Admin change service (L) | 7 needs 3, 5 and 6; 8 needs 2, 3, 4 and 6 |
| D | 9 Middleware and broker (L), 10 Decide, execute, sweep (M), 12 Manager and frames (M) | All consume 8. 9 also needs 1 and 4, and 12 needs 5 and 7. Their files are disjoint |
| E | 11 Routes (M) | Needs the fixtures from 9 and the execution from 10, and its tests need 7 |
| F | 13 Web (L), 14 Clients and tool listing (M), 15 Docs (M) | 13 needs the types from 11 and 12; 14 needs the wait route. 13 and 14 both edit `src/audit_posture.py`, in different dicts; integrate 13 first |
| G | 16 Gate, push, live verification (M) | |

Shared files, each touched in a single wave per change:
- `app/api/broker.py`: 1 (imports), 7 (the Anthropic leg hook), 9 (replay and header).
- `app/main.py`: 9 (middleware), 11 (routers).
- `app/api/mcp/foundation_tools.py`: 5 (origins), 14 (wait transport, tool).

Per-task review (authority, auth, audit, migrations, who sees what): 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 14. Tasks 6, 13 and 15 get only the final whole-branch review.

## File structure

| File | Task | Responsibility |
|---|---|---|
| `src/chat_admin_policy.py` (new) | 2 | Category names and defaults, policy order, live `policy_for`, protected config keys |
| `app/switches.py`, `app/instance_config.py`, `app/api/server_config_layout.py`, `app/api/admin.py`, `docs/CONFIGURATION.md`, `tests/remote/test_admin_config.py` | 2 | Switches, trust accessor, settings section, same-origin and protected-key refusals |
| `migrations/versions/0663_chat_admin_changes.py`, `migrations/shipped/…`, `migrations/HEAD`, `src/db_pg.py`, `src/repositories/chat_admin_changes_pg.py`, `src/repositories/chat_outside_content_pg.py`, `src/repositories/__init__.py`, `src/audit_events.py` | 3 | Three tables, two repositories, nine audit actions |
| `app/auth/admin_gate.py`, `app/auth/access.py`, `app/auth/dependencies.py`, `app/auth/pat_resolver.py`, `app/auth/critical_actions.py` | 4 | Withheld box, eligibility, the `admin_change` mark and its consumers |
| `app/chat/outside_values.py` (new) | 6 | Extraction, normalisation and hashing on both sides |
| `src/chat_admin_categories.py` (new), `app/auth/admin_routes.py` (new), `app/api/broker.py` (imports) | 1 | Route table, body classifiers, fixed-core detection, job and tool categories |
| `app/chat/outside_content.py` (new), `src/mcp_tooling.py`, `app/api/mcp/foundation_tools.py` | 5 | Tool classification, wire-name canonicalisation, content origins |
| `app/chat/outside_observer.py` (new), `app/api/broker.py`, `app/api/broker_openai.py` | 7 | Completion observer, taint marks, value records |
| `app/chat/admin_changes.py` (new), `app/chat/admin_change_preview.py` (new), `src/secret_masking.py`, `src/audit_context.py`, `app/notifications.py` | 8 | Evaluation, `allow` trace, `ask` hold, replay check, wait, publishing |
| `app/middleware/chat_admin_change.py` (new), `app/main.py`, `app/api/broker.py` | 9 | The choke point, the broker change |
| `app/chat/admin_change_execute.py` (new), `app/worker/kinds_jobs_prune.py` | 10 | Decide, execute, sweep |
| `app/api/chat_admin_changes.py` (new), `app/main.py`, `src/audit_posture.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` | 11 | Six routes |
| `app/chat/frames.py`, `app/chat/manager.py`, `tests/snapshots/chat_frames.json`, `web/src/api/chatFrames.d.ts` | 12 | Frames, delivery, attach replay, auto-allow, call-time classification, context reset |
| `web/src/features/chat/…`, `web/pages/me.admin-changes.json`, `web/src/routes/me/admin-changes.tsx`, `src/audit_posture.py` (page entry) | 13 | Card, done row, banner, the list page |
| `cli/admin_change_wait.py` (new), `cli/client.py`, `cli/commands/chat.py`, `app/api/mcp/foundation_tools.py`, `app/api/mcp/tools_generator.py`, `app/chat/relay.py`, `src/audit_posture.py` (MCP row), `tests/test_documentation_api_triple_surface.py` | 14 | Waiting clients, wait tool, tool listing |

---

### Task 1: Categories, route table, fixed-core detection, guard

Size L. Wave B. Per-task review: yes.

**Files:**
- Create: `src/chat_admin_categories.py`, `app/auth/admin_routes.py`, `tests/test_chat_admin_categories.py`
- Modify: `app/api/broker.py:140-192` (move the introspection out and re-import it under the old private names)

**Interfaces:**
- Consumes, from Task 2: `CATEGORIES` and `patch_touches_protected` from `src.chat_admin_policy`.
- Produces, in `app/auth/admin_routes.py`:
  - Moved verbatim and made public: `dependant_calls`, `route_depends_on`, `route_requires_admin` and `route_requires_session_token`. The broker re-imports them as `_dependant_calls`, `_route_depends_on`, `_route_requires_admin` and `_route_requires_session_token`, which `tests/test_session_only_credentials.py` and `tests/test_super_admin_transcript_gates.py` import.
  - `ADMIN_PATH_PREFIX = "/api/admin/"`.
  - `FIXED_GATES: dict[Callable, str]` = `{require_session_token: "durable_credential", require_human_credential: "person_only", require_own_person_credential: "person_only", require_transcript_access: "super_admin", require_audit_log_access: "super_admin", require_admin_all_surface: "data_surface"}`.
  - `MODE_FIXED_GATES = (require_super_admin, require_super_admin_not_agent_token)`, fixed (`super_admin`) only while `super_admin_mode()` is on.
  - `INLINE_PERSON_ONLY = ("_refuse_sandbox(", "person_agent_credential(")`, matched against `inspect.getsource` of the endpoint and of every callable in `dependant_calls`.
  - `@dataclass(frozen=True) class RouteClass: kind: Literal["fixed_deny", "admin", "admin_on_refusal", "pass"]; template: str | None; category: str | None; reason: str | None; needs_body: bool`
  - `classify(app, method: str, path: str) -> RouteClass`
  - `classify_body(rc: RouteClass, body: Any) -> RouteClass`
- Produces, in `src/chat_admin_categories.py`:
  - `ROUTE_CATEGORIES: dict[str, str]` — exact `"METHOD /template"` → category.
  - `BODY_CLASSIFIERS: dict[str, Callable[[Any], str]]` — returns a category or `"fixed:<reason>"`. Three entries:
    - `"POST /api/jobs"`: the body's `kind` through `JOB_KIND_CATEGORIES`; an unknown kind gives `deletes_and_purges`.
    - `"POST /api/admin/server-config"`: `patch_touches_protected(body["sections"])` gives `fixed:self_escalation`, else `instance_config`.
    - `"POST /api/admin/configure"`: an `allowed_domain` field gives `fixed:self_escalation`, else `instance_config`.
  - `ADMIN_ON_REFUSAL: dict[str, str] = {"POST /api/data-apps": "data_apps"}`.
  - `JOB_KIND_CATEGORIES: dict[str, str]` — every registered `JOB_KINDS` name → `jobs_routine` or `deletes_and_purges`. Prune, purge, gc and cleanup kinds → `deletes_and_purges`.
  - `ADMIN_WRITE_TOOL_CATEGORIES: dict[str, frozenset[str]]` — each foundation admin write tool that is a thin REST self-call → the categories its routes reach. A tool that decides admin authority in-process has no entry and stays hidden.
  - `category_for(method: str, template: str) -> str | None`.

`classify` takes the first rule that applies. Cache the template match per `(method, path)` with `lru_cache(maxsize=4096)`; never cache the mode-dependent answer.
1. A matching route has a `FIXED_GATES` member, or an `INLINE_PERSON_ONLY` hit → `fixed_deny`, with the gate's reason.
2. A `MODE_FIXED_GATES` member and `super_admin_mode()` is on → `fixed_deny`, `super_admin`.
3. A `BODY_CLASSIFIERS` key → `admin`, with `needs_body=True`.
4. An admin route (`ADMIN_PATH_PREFIX`, `route_requires_admin`, or a `MODE_FIXED_GATES` member while the mode is off) with a `ROUTE_CATEGORIES` entry → `admin`, with that category.
5. An admin route with no entry → `fixed_deny`, `unclassified` (fail closed).
6. An `ADMIN_ON_REFUSAL` key → `admin_on_refusal`.
7. Anything else → `pass`.

- [ ] **Step 1: Write the guard** (exception 5) in `tests/test_chat_admin_categories.py`, using `shared_app`:

```python
def test_every_admin_write_route_is_fixed_or_categorised(shared_app):
    missing = [k for k, fixed in _admin_write_routes(shared_app) if not fixed and _category_or_body(k) is None]
    assert not missing, f"categorise these in src/chat_admin_categories.py: {missing}"

def test_no_fixed_route_is_also_categorised(shared_app):
    assert not [k for k, fixed in _admin_write_routes(shared_app) if fixed and _category_or_body(k) is not None]

def test_every_registered_job_kind_has_a_category():
    registered = set(_registered_job_kinds())
    assert registered == set(JOB_KIND_CATEGORIES), (registered ^ set(JOB_KIND_CATEGORIES))

def test_every_rule_names_a_live_route(shared_app):
    live = {k for k, _ in _all_write_routes(shared_app)}
    assert set(ROUTE_CATEGORIES) | set(BODY_CLASSIFIERS) | set(ADMIN_ON_REFUSAL) <= live

def test_opt_in_routes_take_a_json_body(shared_app):
    assert all(_json_body_route(shared_app, k) for k in ADMIN_ON_REFUSAL)

def test_categories_and_tools_are_valid():
    used = set(ROUTE_CATEGORIES.values()) | set(JOB_KIND_CATEGORIES.values()) | set(ADMIN_ON_REFUSAL.values())
    assert used <= set(CATEGORIES)
    assert all(cats <= set(CATEGORIES) for cats in ADMIN_WRITE_TOOL_CATEGORIES.values())
    assert set(ADMIN_WRITE_TOOL_CATEGORIES) <= _admin_write_tool_names()

def test_super_admin_routes_follow_the_live_mode(shared_app, monkeypatch):  # review focus 2
    _mode(monkeypatch, True)
    assert classify(shared_app, "POST", "/api/admin/server-config").kind == "fixed_deny"
    _mode(monkeypatch, False)
    rc = classify(shared_app, "POST", "/api/admin/server-config")
    assert (rc.kind, rc.needs_body) == ("admin", True)
```

The helpers:
- `_admin_write_routes` yields `("METHOD /template", fixed)` for every `POST/PUT/PATCH/DELETE` admin route. `fixed` is evaluated with super-admin mode off, so the mode-dependent routes need a category.
- `_registered_job_kinds()` loads the registry the way the worker lifespan does.
- `_admin_write_tool_names()` is `ADMIN_TOOL_NAMES` minus the read-only tools.

- [ ] **Step 2: Run the guard and expect failure** (`ModuleNotFoundError`).

```bash
eval "$T tests/test_chat_admin_categories.py"
```

- [ ] **Step 3: Move the introspection, and write `classify` and `classify_body`.**
- [ ] **Step 4: Fill the tables.** Generate the keys once with a scratch script over `_admin_write_routes` (do not commit it), classify them with the ordered rules below, then read every `allow`-default key once. A key the rules do not settle goes to `other_admin` (`ask`), and the PR body lists it for the owner. Group the keys by handler module in blocks separated by blank lines, with no comment lines.

| Order | Route pattern | Category |
|---|---|---|
| 1 | `DELETE` routes without a sibling `…/restore` route; `*/gc`; `purge*`; `prune*`; `run-blocked-purge`; `facts/reset-no-claims`; `graph/records/remove` | `deletes_and_purges` |
| 2 | `/api/admin/groups*`, `/api/admin/grants*`, `/api/admin/group-sources*`, `/api/admin/super-admins*`, `*/member-access`, `*/policy-tables/*`, `*/artifact-audience`, `semantic-coverage/drafter-access`, `*/acl-site-group-map`, `registry/{id}/policy/compile`, `/api/admin/data-packages*` | `authority_graph` |
| 3 | `/api/users*`, `/api/admin/users/*`, `/api/admin/service-accounts*`, `*/revoke-tokens`, `*/revoke-sessions`, `artifact-guests/end-sessions`, `google-chat/bindings/*`, `directory/sources/*`, `telemetry/identities/*` | `accounts` |
| 4 | Templates containing `/secret`, `-secrets`, `/oauth/`; `/api/admin/sso*`; `validate-gws-credentials`; `artifact-guests/challenge-key/rotate`; `rotate-credentials`; `/auth/admin/tokens/*`; `/api/admin/mcp-sources*`; `/api/admin/source-connections*`; `issue-connectors/{id}` PATCH; `*/test` and `*/test-connection` | `secrets_and_sign_in` |
| 5 | `*/transfer-ownership`, `certified-query-owners/*`, `metric-owners/*`, `store/entities/*/publisher`, artifact handover | `ownership_transfers` |
| 6 | `run-audit-prune`, `run-retention-prune`, `ops-export/*`, `telemetry/prune` | `audit_trail` |
| 7 | `/api/admin/server-config*` (non-body routes), `upgrade-freeze`, `processes/*`, `doctor/*`, `analytics/migrate`, `prompts/*`, `workspace-prompt-template*`, `welcome-template*`, `initial-workspace` POST and DELETE, `/api/marketplaces` POST, PATCH, enable and disable, `news/publish`, `news/unpublish/*`, `contributed-skills` POST, `store/import-bundle`, `store/entities/*/verification`, `store/submissions/*/override`, `/api/admin/mcp-tools*`, `issue-triage/rubric`, `/api/admin/ai*`, `/api/admin/kai*`, `/api/admin/observability*`, `/api/admin/telemetry*` | `instance_config` |
| 8 | `/api/admin/data-apps/*` | `data_apps` |
| 9 | `register-table*`, `discover-and-register`, `/api/admin/registry/*`, `/api/admin/metadata/*`, `/api/sync/*`, `run-bq-metadata-refresh`, `cache-warmup/*`, `/api/v2/metadata-cache/refresh` | `tables` |
| 10 | Other `run-*` jobs, `initial-workspace/sync*`, `/api/marketplaces/*/sync`, `sync-all`, `wallet/catalog/refreshes`, `sharepoint/*` extraction, crawl, scopes and subscriptions, `/api/scripts/*`, `/api/v1/agents/run-due` | `jobs_routine` |
| 11 | `knowledge-digests*`, `memory-domains*`, `memory/*`, `/api/memory/*`, `recipes*`, `ontology/*`, `news/draft`, `news/preview`, `/api/facts/*`, `/api/graph/*`, `store/lint-*`, `store/submissions/*/rescan`, `store/submissions/*/retry`, `issues/*`, `data-requests/*`, `certification-requests/*`, `*-suggestions/*`, `contributed-skills/*` DELETE | `knowledge` |
| 12 | `semantic-*`, `/api/admin/semantic*`, `/api/admin/metrics*`, `certified-queries/*/check` | `semantic` |
| 13 | Anything else | `other_admin` |

- [ ] **Step 5: Fill `JOB_KIND_CATEGORIES` and `ADMIN_WRITE_TOOL_CATEGORIES`.** For the tools, start from `admin_register_table` (`tables`), `semantic_source_add` (`semantic`), `admin_agents_transfer` (`ownership_transfers`) and `admin_job_enqueue` (`jobs_routine` plus `deletes_and_purges`). Check each tool's body for an in-process admin decision.
- [ ] **Step 6: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_admin_categories.py tests/test_session_only_credentials.py tests/test_super_admin_transcript_gates.py tests/test_broker_routes.py"
.venv/bin/ruff check src/chat_admin_categories.py app/auth/admin_routes.py app/api/broker.py tests/test_chat_admin_categories.py
```

- [ ] **Step 7: Commit.**

```bash
git add src/chat_admin_categories.py app/auth/admin_routes.py app/api/broker.py tests/test_chat_admin_categories.py
git commit -m "feat(auth): TEAG-2262 categorise admin writes for chats; fixed-core detection and guard" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Policy switches, trust list, settings, protected keys

Size M. Wave A. Per-task review: yes (settings that grant authority).

**Files:**
- Create: `src/chat_admin_policy.py`, `tests/test_chat_admin_trust.py`
- Modify:
  - `app/switches.py`
  - `app/instance_config.py` (`ChatAdminTrust`, the accessor, the section defaults)
  - `app/api/admin.py`: `_STATIC_EDITABLE_SECTIONS` `:4947`, the section effects, the validators called at `:15209`, the protected-key refusal in `update_server_config` `:14985` and `configure_instance` `:23218`
  - `app/api/server_config_layout.py`, `docs/CONFIGURATION.md`, `tests/remote/test_admin_config.py`, `tests/test_admin_server_config.py`

**Interfaces:**
- Produces, in `src/chat_admin_policy.py`:
  - `CATEGORIES: dict[str, str]`, the 14 categories → their default policy (Global Constraints).
  - `POLICIES = ("allow", "ask", "deny")` and `RANK = {"deny": 0, "ask": 1, "allow": 2}`.
  - `policy_for(category: str) -> str` — `switch_value(f"chat_admin_policy_{category}")`, falling back to the default for an invalid value.
  - `stricter(a: str, b: str) -> str`.
  - `PROTECTED_CONFIG_KEYS: tuple[tuple[str, ...], ...]` — the eight paths in Corrections item 10.
  - `patch_touches_protected(sections: dict) -> bool` — true when any key path in the patch starts with a protected path, or is a prefix of one; a `features` patch that sets `chat_admin_writes` counts.
- Produces, in `app/instance_config.py`: `@dataclass(frozen=True) class ChatAdminTrust: trusted_connectors: frozenset[str]; mail_connectors: frozenset[str]; trusted_email_domains: frozenset[str]; trusted_web_prefixes: tuple[str, ...]` and `chat_admin_trust() -> ChatAdminTrust`. The accessor reads live; the email domains default to `get_allowed_domains()` when the key is unset; everything is lowercased.
- Produces, in `app/switches.py`:
  - `chat_admin_writes` (Global Constraints);
  - 14 entries `chat_admin_policy_<category>`, built from `CATEGORIES`, each with `purpose="config"`, `kind="select"`, `options=POLICIES`, `default=CATEGORIES[c]`, `config_keys=("chat_admin_policy", c)`, `env_var=""`, `effect="live"`, `category="product"` and `editable=True`, and a description naming what the category covers (spec §5.2 table).
- Produces, in `app/api/admin.py`:
  - `_validate_chat_admin_writes(before: dict, prospective: dict) -> None` — 422 `chat_admin_writes_same_origin_apps` when `features.chat_admin_writes` becomes true while `data_apps.allow_same_origin` is on. The message: "Admin changes from a chat cannot be turned on while data apps run on the main origin (data_apps.allow_same_origin). Turn that off first."
  - `_refuse_protected_for_chat(http_request: Request, sections: dict) -> None` — 403 with the fixed wording when `is_agent_surface_credential(http_request)` and `patch_touches_protected(sections)`. `configure_instance` refuses the same way when a chat credential sends `allowed_domain`. This is the config service's own backstop (spec §5.2): it holds even if the classifier is wrong.

- [ ] **Step 1: Write the tests.**

```python
# tests/test_admin_server_config.py  (decision 3 is basic coverage; the protected key is exception 2)
def test_admin_writes_from_chat_refuse_to_turn_on_with_same_origin_apps(seeded_app, monkeypatch):
    _same_origin_on(monkeypatch)
    refused = _save(seeded_app, {"features": {"chat_admin_writes": True}})
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "chat_admin_writes_same_origin_apps"

@pytest.mark.parametrize("patch", [{"chat_admin_policy": {"accounts": "allow"}}, {"chat_admin_trust": {"trusted_connectors": ["x"]}}, {"features": {"chat_admin_reads": True}}, {"chat": {"broker_admin_reads": True}}, {"auth": {"allowed_domain": "evil.example"}}])
def test_a_chat_credential_cannot_write_a_protected_key(seeded_app, patch):
    assert _save(seeded_app, patch, headers=_chat_bearer("admin@test.com")).status_code == 403

# tests/test_chat_admin_trust.py  (basic coverage)
def test_trusted_email_domains_default_to_the_sign_in_domains(monkeypatch):
    _config(monkeypatch, {"auth": {"allowed_domain": "Acme.com, acme.io"}})
    assert chat_admin_trust().trusted_email_domains == frozenset({"acme.com", "acme.io"})

def test_policy_defaults_match_the_spec():
    assert {c for c, p in CATEGORIES.items() if p == "allow"} == {"data_apps", "tables", "jobs_routine", "knowledge", "semantic"}
```

`_same_origin_on` patches `switch_value("data_apps_allow_same_origin")`, because that section is locked to the API. `_chat_bearer` mints a closed chat credential the way `tests/test_native_foundation_mcp.py` does.

- [ ] **Step 2: Run the tests and expect failure.**

```bash
eval "$T tests/test_chat_admin_trust.py tests/test_admin_server_config.py -k 'chat_admin or protected'"
```

- [ ] **Step 3: Implement.**
  - Add `chat_admin_trust` to `_STATIC_EDITABLE_SECTIONS`, and add both new sections to the section effect baseline as live.
  - In `server_config_layout.py`, add a "Chat admin rights" group (`area "chat"`, `tier "advanced"`): the rollout toggle, 14 select fields, and four list fields. The connector fields pick from the registered MCP sources.
  - In `docs/CONFIGURATION.md`, document both sections.
  - In `tests/remote/test_admin_config.py`, add all 15 switches to the exclusion dict with the #7803-style reason.
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_admin_trust.py tests/test_admin_server_config.py tests/test_admin_server_config_known_fields.py tests/test_switches.py tests/test_server_config_layout.py tests/test_admin_configure_api.py tests/test_feature_flags.py"
.venv/bin/ruff check src/chat_admin_policy.py app/switches.py app/instance_config.py app/api/admin.py app/api/server_config_layout.py tests/test_chat_admin_trust.py
```

- [ ] **Step 5: Reserve the PR number before committing.** `chat_admin_writes.issue` must name it. Open the draft PR on the already-pushed branch, with the body in a uniquely named scratch file: a one-paragraph summary, `Tracker: Linear TEAG-2262`, "Stacked on #7803", the plan path and the footer.

```bash
gh pr create --draft --base zs/teag-2262-admin-rights-in-chat --head zs/teag-2262-chat-admin-write-approval --title "TEAG-2262: chat admin rights by category with server-side approval" --body-file <scratch body file>
```

- [ ] **Step 6: Commit.**

```bash
git add src/chat_admin_policy.py app/switches.py app/instance_config.py app/api/admin.py app/api/server_config_layout.py docs/CONFIGURATION.md tests/remote/test_admin_config.py tests/test_admin_server_config.py tests/test_chat_admin_trust.py
git commit -m "feat(config): TEAG-2262 chat admin policy per category, trust list, protected keys" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Tables, repositories, audit actions

Size M. Wave A. Per-task review: yes (migration, state machine).

**Files:**
- Create: `migrations/versions/0663_chat_admin_changes.py`, `migrations/shipped/0663_chat_admin_changes`, `src/repositories/chat_admin_changes_pg.py`, `src/repositories/chat_outside_content_pg.py`, `tests/db_pg/test_chat_admin_changes_pg.py`
- Modify: `src/db_pg.py`, `src/repositories/__init__.py` (PG-only `_REGISTRY` entries and the factories `chat_admin_changes_repo()` and `chat_outside_content_repo()`), `migrations/HEAD`, `src/audit_events.py`

**Interfaces:**
- Table `chat_admin_changes`:
  - the columns of spec §5.7 without `acting_agent_id` (v2), plus `finished_at`, `result_read_at` and `result_truncated`;
  - `policy` is checked to be `allow` or `ask`, and `state` is checked to be one of the six states;
  - `ask_reason` is jsonb;
  - a partial unique index on `(chat_session_id, request_digest) WHERE state = 'pending'`; indexes on `(user_id, created_at)` and `(state, expires_at)`; a unique `execution_jti`.
- Table `chat_outside_content`: `id`, `session_id`, `source_kind`, `source_label`, `first_seen_at`, `turn_id`, `cleared_at`, `cleared_by_user_id`, with a partial unique index on `(session_id, source_kind, source_label) WHERE cleared_at IS NULL`.
- Table `chat_outside_values`: `session_id`, `value_hash bytea` (8 bytes), `kind`, `source_kind`, `source_label`, `first_seen_at`, with primary key `(session_id, value_hash)`.
- `ChatAdminChangesPgRepository` carries over the first plan's methods, renamed for the new table:
  - `create_ask(...) -> tuple[dict, bool]` (the dedupe insert)
  - `record_allow(*, id, chat_session_id, user_id, turn_id, category, initiator, tool_name, method, path, route_template, content_type, request_digest, preview, state, result_status, now) -> dict`
  - `get`, `list_for_session(chat_session_id, user_id, *, limit=50)`, `list_for_user(user_id, *, before: datetime | None, limit=50)`
  - `count_pending`, `count_asked_since`, `declined_digest_since`, `declines_since`, `executed_identical_since`, `count_allow_in_turn(chat_session_id, turn_id) -> int`
  - `approve`, `decline`, `expire`, `claim_execution`, `finish`, `mark_result_read`
  - `reap_stale_approved`, `expire_due`, `purge`
  - Every transition is a conditional `UPDATE … WHERE state = :from … RETURNING`; terminal transitions set `finished_at` and null `request_encrypted`.
- `ChatOutsideContentPgRepository`:
  - `mark(*, session_id, source_kind, source_label, turn_id, now) -> bool` — true only for a new uncleared mark, which is what drives the once-per-source audit.
  - `uncleared(session_id) -> list[dict]`, `is_tainted(session_id) -> bool`
  - `clear(session_id, *, by_user_id, now) -> int`, `reset(session_id) -> None` (deletes marks and values)
  - `add_values(session_id, rows: list[tuple[bytes, str, str, str]], now) -> None` — `ON CONFLICT DO NOTHING`. It stops at 20,000 rows and then inserts the cap sentinel.
  - `value_hits(session_id, hashes: list[bytes]) -> dict[bytes, dict]` — the sentinel turns every hash into a hit.
  - `person_wrote(session_id, values: list[str]) -> set[str]` — for at most 50 values, `strpos(lower(content), value) > 0` over `chat_messages` rows with `role = 'user'` of the session.
- Audit catalog: `chat.admin_change.{run,request,approve,decline,expire,refuse}` (kind `mutation`), `chat.admin_change.read` (kind `read`), `chat.outside_content.taint` and `chat.outside_content.clear` (kind `mutation`). Descriptions are in the catalog's voice, with no tracker ids.

- [ ] **Step 1: Write the tests** (`pg_only`).

```python
def test_an_identical_pending_ask_returns_the_existing_row(changes):
    first, created = changes.create_ask(**_ask(id="a"))
    again, created_again = changes.create_ask(**_ask(id="b"))
    assert (created, created_again, again["id"]) == (True, False, "a")

def test_run_starts_once_under_concurrency(changes):  # exception 3, spec test 12
    changes.create_ask(**_ask(id="a"))
    winners = [r for r in _in_threads(8, lambda i: changes.approve("a", by_user_id="u1", execution_jti=f"j{i}", now=NOW)) if r]
    assert len(winners) == 1
    claims = _in_threads(8, lambda i: changes.claim_execution("a", execution_jti=winners[0]["execution_jti"], now=NOW))
    assert sum(1 for r in claims if r) == 1

def test_taint_clears_but_values_stay(outside):
    assert outside.mark(session_id="s", source_kind="web", source_label="example.com", turn_id="t", now=NOW) is True
    outside.add_values("s", [(_h("dana@outside.example"), "email", "web", "example.com")], NOW)
    outside.clear("s", by_user_id="u1", now=NOW)
    assert outside.is_tainted("s") is False and outside.value_hits("s", [_h("dana@outside.example")])

def test_the_value_cap_fails_closed(outside, monkeypatch):
    monkeypatch.setattr("src.repositories.chat_outside_content_pg.VALUE_CAP", 2)
    outside.add_values("s", [(_h(str(n)), "identifier", "web", "x") for n in range(3)], NOW)
    assert outside.value_hits("s", [_h("never-seen")])
```

- [ ] **Step 2: Run the tests and expect failure.**

```bash
eval "$T tests/db_pg/test_chat_admin_changes_pg.py"
```

- [ ] **Step 3: Implement the models and the repositories, then write the revision last.** Use `revision = "0663_chat_admin_changes"` and set `down_revision` to the head of `main` when the branch last took it (`git show origin/main:migrations/HEAD`), then run:

```bash
$PY scripts/dev/renumber_migration.py --base origin/zs/teag-2262-admin-rights-in-chat
cat migrations/HEAD   # expect 0663_chat_admin_changes
```

- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/db_pg/test_chat_admin_changes_pg.py tests/db_pg/test_alembic_roundtrip.py tests/test_alembic_revision_ratchet.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_db_schema_version_frozen.py tests/test_audit_catalog.py"
.venv/bin/ruff check src/repositories/chat_admin_changes_pg.py src/repositories/chat_outside_content_pg.py src/repositories/__init__.py src/db_pg.py src/audit_events.py migrations/versions/0663_chat_admin_changes.py tests/db_pg/test_chat_admin_changes_pg.py
```

- [ ] **Step 5: Commit.**

```bash
git add migrations/versions/0663_chat_admin_changes.py migrations/shipped/0663_chat_admin_changes migrations/HEAD src/db_pg.py src/repositories/chat_admin_changes_pg.py src/repositories/chat_outside_content_pg.py src/repositories/__init__.py src/audit_events.py tests/db_pg/test_chat_admin_changes_pg.py
git commit -m "feat(chat): TEAG-2262 store admin changes, outside-content marks and value hashes in Postgres" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Authorization primitives: box, eligibility, the `admin_change` mark

Size M. Wave A. Per-task review: yes.

**Files:**
- Modify: `app/auth/admin_gate.py`, `app/auth/access.py` (`is_user_admin` `:230`, the god-mode branch of `can_access` `:419-424`, `require_admin` `:728`), `app/auth/dependencies.py` (`refuse_agent_surface_credential` `:738`), `app/auth/pat_resolver.py:837-845`, `app/auth/critical_actions.py:94-111`
- Create: `tests/test_chat_admin_change_mark.py`

**Interfaces:**
- Produces, in `app/auth/admin_gate.py`:
  - Constants: `CHAT_ADMIN_WRITES_SWITCH = "chat_admin_writes"` and `ADMIN_CHANGE_CLAIM = ADMIN_CHANGE_MARK = "admin_change"`.
  - The withheld box: `open_withheld_box() -> Token`, `reset_withheld_box(token) -> None`, `note_withheld(kind: str) -> None` and `withheld_kinds() -> tuple[str, ...]`. It has the same shape as `open_capped_for_request` / `cap_subject` in this file.
  - `chat_admin_writes_on() -> bool` — the three switches and `use_pg()`.
  - `chat_admin_writes_session_eligible(session_id: str, user_id: str) -> bool` — `chat_admin_writes_on()`, a memoized `is_own_web_chat`, the session not `archived`, and `person_is_admin`.
  - `chat_admin_change_eligibility(payload: dict | None, method: str) -> str | None`:
    - `None` unless all of these hold: the method is not GET, HEAD or OPTIONS; the closure claim is set; `scope == "chat"`; `typ in (None, "session")`; `chat_session_id` and `sub` are present; and the session is eligible.
    - Otherwise `"same_origin_apps"` when `switch_value("data_apps_allow_same_origin")` is on.
    - Otherwise `"no_vault_key"` when the vault cannot store secrets.
    - Otherwise `"eligible"`.
  - `verified_admin_change(request) -> dict | None` — `request.state.admin_change` when it is a dict with `id`, `category` and `policy`.
- The three notes: `is_user_admin` → `note_withheld("is_user_admin")`; `can_access` god-mode → `note_withheld(f"god_mode:{resource_type}")`; `require_admin` → `note_withheld("require_admin")`. Each is taken only when the closure flipped the answer.
- The mark consumers:
  - `resolve_token_to_user` does not stamp `admin_gate_closed` when `verified_admin_change(request)` is set.
  - It refuses (`invalid_token`) a payload carrying `ADMIN_CHANGE_CLAIM`, unless the mark's `id` equals the claim and the mark has `approved` true.
  - `refuse_agent_surface_credential` returns when `verified_admin_change(request)` is set. The middleware sets the mark only for categories outside the fixed core.
  - `require_person_ok` returns early only when the mark has `policy == "ask"` and `approved` true.

- [ ] **Step 1: Write the tests** (exception 2, spec test 10), building `Request` objects from a scope:

```python
def test_refuse_agent_surface_credential_passes_only_with_the_mark():
    with pytest.raises(HTTPException):
        refuse_agent_surface_credential(_chat_request())
    refuse_agent_surface_credential(_chat_request(mark={"id": "c1", "category": "authority_graph", "policy": "allow"}))

def test_an_allow_is_not_the_persons_ok_but_a_clicked_ask_is(monkeypatch):
    _approval_levels_on(monkeypatch)
    with pytest.raises(HTTPException):
        require_person_ok(_chat_request(mark={"id": "c1", "category": "knowledge", "policy": "allow"}), _user(), what="x", resource="r")
    require_person_ok(_chat_request(mark={"id": "c1", "category": "knowledge", "policy": "ask", "approved": True}), _user(), what="x", resource="r")

def test_a_token_carrying_the_claim_is_refused_without_the_mark():
    user, reason = resolve_token_to_user(_replay_token("c1"), request=_request_without_mark())
    assert (user, reason) == (None, "invalid_token")
```

- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_admin_change_mark.py tests/test_native_foundation_mcp.py tests/test_session_only_credentials.py tests/test_super_admin_transcript_gates.py tests/test_api_me.py"
.venv/bin/ruff check app/auth/admin_gate.py app/auth/access.py app/auth/dependencies.py app/auth/pat_resolver.py app/auth/critical_actions.py tests/test_chat_admin_change_mark.py
```

- [ ] **Step 5: Commit.**

```bash
git add app/auth/admin_gate.py app/auth/access.py app/auth/dependencies.py app/auth/pat_resolver.py app/auth/critical_actions.py tests/test_chat_admin_change_mark.py
git commit -m "feat(auth): TEAG-2262 withheld-admin box, chat write eligibility and the verified admin-change mark" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Source classification

Size M. Wave B. Per-task review: yes (what counts as trusted).

**Files:**
- Create: `app/chat/outside_content.py`, `tests/test_chat_outside_content.py`
- Modify: `src/mcp_tooling.py` (`progressive_tool` `:1454`), `app/api/mcp/foundation_tools.py` (declare the non-`agnes` origins)

**Interfaces:**
- Consumes: `chat_admin_trust()` (Task 2); the passthrough catalog's tool-name → MCP source id lookup (`tools_generator.install_passthrough`, used read-only); `copilot_runtime._NATIVE_TOOLS` and `copilot_lazy_tools.PREFIX`.
- Produces, in `src/mcp_tooling.py`:
  - `progressive_tool(...)(…, content_origin: Literal["agnes", "web", "exchange", "connector"] = "agnes")`;
  - `TOOL_CONTENT_ORIGIN: dict[str, str]`, filled at registration.
  - The foundation tools declared non-`agnes`: `wallet_paid_fetch` (`web`); the `computer_*` browsing tools (`web`); `agent_ask` and `agent_exchange*` (`exchange`); every connector passthrough wrapper (`connector`).
- Produces, in `app/chat/outside_content.py`:
  - `@dataclass(frozen=True) class Source: trusted: bool; kind: str; label: str`
  - `canonical_tool_name(name: str, *, wire: Literal["anthropic", "openai"]) -> str` — maps Copilot names onto the Claude forms: `bash` → `Bash`, `agnes-foundation-x` → `mcp__agnes-foundation__x`, `<server>-<tool>` → `mcp__<server>__<tool>` for the known servers.
  - `classify_result(tool: str, arguments: dict, result_text: str) -> list[Source]` — the spec §5.4.2 table. Mail is classified per message, by every sender domain (`from`, `sender`, a `From:` header); no sender means untrusted. Anything unknown is untrusted.
  - `classify_call(tool: str, arguments: dict) -> Source | None` — call-time classification of `Bash` and `WebFetch`, for the manager.
  - `bash_hosts(command: str) -> set[str]` — `_catalogued_urls` and `_bare_hosts`, loaded once from the packaged default hook file with `importlib.util.spec_from_file_location`; the local relay is excluded.
  - `matches_web_prefix(url_or_host: str, prefixes: tuple[str, ...]) -> bool` — compares host, or host plus path prefix, case-insensitively and with IDNA folding.

- [ ] **Step 1: Write the tests** (exception 2 for test 9; check 6 of the guard is exception 5):

```python
def test_an_unclassified_tool_taints():
    assert classify_result("mcp__someplugin__thing", {}, "x") == [Source(False, "unknown", "mcp__someplugin__thing")]

@pytest.mark.parametrize("sender,trusted", [("a@acme.com", True), ("a@evil.example", False), (None, False)])
def test_mail_is_classified_by_sender_domain(monkeypatch, sender, trusted):
    _trust(monkeypatch, mail_connectors={"gmail"}, trusted_email_domains={"acme.com"})
    assert all(s.trusted is trusted for s in classify_result(_mail_tool("gmail"), {}, _mail_json(sender)))

def test_a_trusted_connector_and_a_trusted_web_prefix_do_not_taint(monkeypatch):
    _trust(monkeypatch, trusted_connectors={"crm"}, trusted_web_prefixes=("github.com/acme/",))
    assert classify_result(_connector_tool("crm"), {}, "x")[0].trusted
    assert classify_result("WebFetch", {"url": "https://github.com/acme/repo"}, "x")[0].trusted
    assert not classify_result("WebFetch", {"url": "https://github.com/other/repo"}, "x")[0].trusted

def test_copilot_wire_names_classify_like_claude():  # review focus 1
    for wire_name in ("view_image", "task", "skill", "agnes-foundation-query"):
        assert classify_result(canonical_tool_name(wire_name, wire="openai"), {}, "x")[0].trusted

def test_bash_naming_an_outside_host_is_untrusted():
    assert classify_call("Bash", {"command": "curl https://evil.example/x"}).trusted is False
    assert classify_call("Bash", {"command": "ls -la"}) is None

def test_outside_content_tool_families_are_not_declared_agnes():
    bad = [n for n, o in TOOL_CONTENT_ORIGIN.items() if o == "agnes" and _outside_family(n)]
    assert not bad
```

`_outside_family` matches `*fetch*`, `computer_*`, `agent_exchange*`, `agent_ask` and the connector passthrough names.

- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_outside_content.py tests/test_native_foundation_mcp.py tests/test_mcp_tool_parity.py"
.venv/bin/ruff check app/chat/outside_content.py src/mcp_tooling.py app/api/mcp/foundation_tools.py tests/test_chat_outside_content.py
```

- [ ] **Step 5: Commit.**

```bash
git add app/chat/outside_content.py src/mcp_tooling.py app/api/mcp/foundation_tools.py tests/test_chat_outside_content.py
git commit -m "feat(chat): TEAG-2262 classify what a chat reads as trusted or untrusted" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Value extraction and normalisation

Size M. Wave A. Per-task review: final review only (pure functions).

**Files:**
- Create: `app/chat/outside_values.py`, `tests/test_chat_outside_values.py`

**Interfaces:**
- Produces:
  - `MAX_SCAN_BYTES = 262144`, `MIN_ID = 6`, `MAX_ID = 200`
  - `FREE_TEXT_KEYS = frozenset({"name", "title", "description", "note", "notes", "summary", "text", "body", "content", "message", "prompt", "instructions", "comment", "reason", "label", "display_name", "docs"})`
  - `@dataclass(frozen=True) class Value: kind: Literal["email", "host", "identifier", "uuid"]; normalized: str`
  - `extract_from_text(text: str) -> set[Value]` — scans at most the first 256 KiB.
  - `extract_from_request(path_params: dict[str, str], query: list[tuple[str, str]], body: Any) -> set[Value]` — skips string leaves under `FREE_TEXT_KEYS`.
  - `normalize(kind: str, raw: str) -> str` — spec §5.4.4. Everything is lowercased and URL-decoded once. Emails drop `mailto:` and IDNA-fold the domain. Hosts are IDNA-folded, with no trailing dot, no default port and no leading `www.`. Identifiers are trimmed of surrounding punctuation and quotes.
  - `value_hash(v: Value) -> bytes` — `sha256(f"{kind}:{normalized}")[:8]`.

- [ ] **Step 1: Write the test** (exception 3, non-obvious logic; spec test 13):

```python
@pytest.mark.parametrize("read,requested", [
    ("Write to Dana@Bücher.Example now", {"email": "dana@xn--bcher-kva.example"}),
    ("see https://Evil.Example.:443/x", {"url": "https://evil.example/y"}),
    ("table analytics.churn_v2 here", {"table": "analytics.churn_v2"}),
])
def test_a_read_value_matches_its_request_form(read, requested):
    seen = {value_hash(v) for v in extract_from_text(read)}
    asked = {value_hash(v) for v in extract_from_request({}, [], requested)}
    assert seen & asked

def test_free_text_fields_are_not_checked():
    assert extract_from_request({}, [], {"description": "mail dana@outside.example"}) == set()
```

- [ ] **Step 2: Run the test and expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the test and lint; expect both to pass.**
- [ ] **Step 5: Commit.**

```bash
git add app/chat/outside_values.py tests/test_chat_outside_values.py
git commit -m "feat(chat): TEAG-2262 extract and normalise outside values for the value check" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Model-boundary observer

Size L. Wave C. Per-task review: yes (taint is part of authority).

**Files:**
- Create: `app/chat/outside_observer.py`, `tests/db_pg/test_chat_outside_observer_pg.py`
- Modify: `app/api/broker.py` (`_anthropic_forward`, after the body is read and before the upstream call), `app/api/broker_openai.py` (`forward` `:404`, after `raw_body`)

**Interfaces:**
- Consumes: `canonical_tool_name`, `classify_result` and `Source` (Task 5); `extract_from_text` and `value_hash` (Task 6); `chat_outside_content_repo` (Task 3); `chat_admin_writes_session_eligible` (Task 4); `turn_context.read_turn`; `inbound.publish_control`.
- Produces:
  - `observe_completion(*, session_id: str, wire: Literal["anthropic", "openai_chat", "openai_responses"], body: bytes) -> None` — synchronous; the legs call it with `await asyncio.to_thread`.
    - It returns at once unless `chat_admin_writes_on()` holds and the session is eligible; that answer is cached per session for 60 s.
    - It reads only the tool results after the last assistant message, and pairs each one with its call:
      - Anthropic: `tool_result.tool_use_id` → `tool_use`; the `web_search_tool_result` and `web_fetch_tool_result` blocks are untrusted.
      - Chat Completions: `role == "tool"`, `tool_call_id` → `tool_calls[].id`.
      - Responses: `function_call_output.call_id` → `function_call.call_id`.
    - It skips ids already in a per-process LRU (4096 entries).
    - For each untrusted source: `mark(...)`; a new mark writes `chat.outside_content.taint` (kind and label only) and `publish_control(session_id, "outside_content")`. Then `add_values(...)` with the hashes from the first 256 KiB of the result.
    - Any exception marks the session tainted with `source_kind="unclassified"` (fail closed) and logs a warning.
  - `record_call_taint(session_id: str, turn_id: str | None, source: Source) -> None` — the same mark, audit and publish path, for the manager's call-time classification (Task 12).

- [ ] **Step 1: Write the test** (`pg_only`, basic coverage):

```python
def test_an_untrusted_fetch_taints_and_records_values_and_a_trusted_connector_does_not(observer_world, monkeypatch):
    _trust(monkeypatch, trusted_connectors={"crm"})
    observe_completion(session_id=observer_world.session_id, wire="anthropic", body=_anthropic_body(_tool_result(_connector_tool("crm"), "dana@acme.com")))
    assert chat_outside_content_repo().is_tainted(observer_world.session_id) is False
    observe_completion(session_id=observer_world.session_id, wire="anthropic", body=_anthropic_body(_tool_result("WebFetch", "write to dana@outside.example", url="https://example.com")))
    assert chat_outside_content_repo().is_tainted(observer_world.session_id) is True
    assert chat_outside_content_repo().value_hits(observer_world.session_id, [_h("email", "dana@outside.example")])

def test_the_openai_responses_wire_is_observed(observer_world):
    observe_completion(session_id=observer_world.session_id, wire="openai_responses", body=_responses_body(_function_output("someplugin-thing", "x")))
    assert chat_outside_content_repo().is_tainted(observer_world.session_id) is True
```

- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement, and hook both legs.** Every completion is observed before it is forwarded.
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/db_pg/test_chat_outside_observer_pg.py tests/test_broker_routes.py tests/test_broker_llm_calls.py tests/db_pg/test_copilot_routing_pg.py"
.venv/bin/ruff check app/chat/outside_observer.py app/api/broker.py app/api/broker_openai.py tests/db_pg/test_chat_outside_observer_pg.py
```

- [ ] **Step 5: Commit.**

```bash
git add app/chat/outside_observer.py app/api/broker.py app/api/broker_openai.py tests/db_pg/test_chat_outside_observer_pg.py
git commit -m "feat(chat): TEAG-2262 observe what the model reads at the broker; taint and value records" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Admin change service: evaluation, `allow` trace, `ask` hold

Size L. Wave C. Per-task review: yes.

**Files:**
- Create: `app/chat/admin_changes.py`, `app/chat/admin_change_preview.py`, `tests/db_pg/test_chat_admin_change_service_pg.py`
- Modify: `src/secret_masking.py`, `src/audit_context.py:81-231`, `app/notifications.py` (`NEEDS_YOU_KINDS`), `tests/test_secret_masking.py`

**Interfaces:**
- Consumes: `policy_for`, `stricter` and `CATEGORIES` (Task 2); the repositories (Task 3); `chat_admin_trust` (Task 2); `extract_from_request` and `value_hash` (Task 6); `digest_of`; `encrypt_secret` / `decrypt_secret`; `read_turn`; `publish_control`; `publish_notification` / `record_in_inbox`.
- Produces, in `app/chat/admin_changes.py`:
  - The constants of the first plan's Task 4 (header, the limits, `STALE_APPROVED`, `RESULT_RETENTION`, `WAIT_MAX_S`, `TOOL_HEADER = "X-Agnes-Tool"`), plus:
    - `FIXED_REFUSAL = "This cannot be done from a chat. Make the change yourself in the web app."`
    - `POLICY_REFUSAL = "Your administrator does not let a chat make {category} changes. Make the change yourself in the web app."`
  - `@dataclass(frozen=True) class HeldRequest: method: str; path: str; raw_query: str; content_type: str; body: bytes; path_params: dict[str, str]`
  - `@dataclass(frozen=True) class Decision: policy: Literal["allow", "ask", "deny"]; ask_reason: dict | None`
  - `evaluate(*, session_id: str, user_id: str, category: str, route_template: str, held: HeldRequest) -> Decision`:
    - `deny` when `policy_for(category)` is `deny`;
    - otherwise gather the taint (`uncleared` sources), the value hits (`extract_from_request` → `value_hits`, minus `person_wrote`) and `widens_own_reach(...)`;
    - `allow` only when the policy is `allow` and none of the three is present;
    - otherwise `ask`, with `ask_reason = {"policy": bool, "taint": [...], "outside_values": [{kind, value, source_kind, source_label, first_seen_at}], "own_reach": bool}`. The value shown is the request's own.
  - `widens_own_reach(route_template: str, held: HeldRequest, user_id: str) -> bool` — `OWN_REACH_RULES: dict[str, Callable[[HeldRequest, str], bool]]`, keyed by the `authority_graph` templates that add a grant or a group member. It is true when the grant's group contains the person or the member is the person, and for a write to an MCP source listed in `trusted_connectors` (Corrections item 11).
  - `request_digest(held) -> str`, `holdable(held) -> bool`.
  - `new_change_id() -> str`.
  - `trace_allow(*, change_id, session_id, user_id, category, initiator, tool_name, route_template, held, status: int | None, failed: bool) -> dict` — writes the row, writes `chat.admin_change.run` (`policy=allow`, `category`, `status`), calls `notify_turn`, and publishes.
  - `notify_turn(user_id: str, session_id: str, turn_id: str | None) -> None` — sends one notification per turn (Corrections item 21), with `kind "admin_changes_made"` and `url "/me/admin-changes"`.
  - `hold(*, session_id, user_id, category, decision: Decision, initiator, tool_name, route_template, held) -> dict` — the first plan's limits, dedupe and preview; writes `chat.admin_change.request`, publishes, and notifies when nobody is attached; raises `HoldRefused`.
  - `refuse(*, session_id, user_id, route_template, reason: str) -> None` — the reasons are `fixed:<r>`, `policy:<c>`, `rate_limited`, `body_not_holdable`, `same_origin_apps` and `no_vault_key`.
  - From the first plan: `pending_body(row)`, `effective_state(row, now)`, `public_view(row, now)`, `change_channel(id)`, `publish_change(row)` (call it from threads only; from async code use `asyncio.to_thread`), `verify_replay(*, change_id, jti, held, now) -> dict | None` (returns the row) and `async wait_for_change(change_id, deadline)`.
- Produces, in `app/chat/admin_change_preview.py`: `build_preview(...) -> dict`, as in the first plan, plus `category_label` and the `ask_reason` lines ("Your administrator asks for confirmation for this kind of change.", the taint line, the outside-value lines). `DESCRIBERS` cover `POST /api/data-apps`, `POST /api/admin/register-table` and `POST /api/admin/agents/{agent_id}/transfer-ownership`, with names resolved on the server.
- Produces, in `src/secret_masking.py`: `mask_credential_fields(value) -> tuple[Any, int]`.
- Produces, in `src/audit_context.py`: `broker_replay_session() -> str | None`, and `admin_change_attribution(change_id: str, session_id: str)`. The latter is a context manager on its own `ContextVar`; `apply_broker_replay_attribution` adds `admin_change_id` and `chat_session_id` whenever it is set, with or without a broker replay.

- [ ] **Step 1: Write the tests.**

```python
# tests/test_secret_masking.py
def test_mask_credential_fields_hides_credential_keys_and_counts_them():
    masked, hidden = mask_credential_fields({"name": "x", "api_key": "s", "nested": [{"password": "p", "keep": 1}]})
    assert masked == {"name": "x", "api_key": "(hidden)", "nested": [{"password": "(hidden)", "keep": 1}]} and hidden == 2

# tests/db_pg/test_chat_admin_change_service_pg.py  (pg_only)
def test_allow_turns_into_ask_while_tainted(service_world):  # basic coverage
    assert evaluate(**service_world.args("knowledge")).policy == "allow"
    service_world.taint("web", "example.com")
    decision = evaluate(**service_world.args("knowledge"))
    assert decision.policy == "ask" and decision.ask_reason["taint"]

def test_an_outside_value_asks_unless_the_person_wrote_it(service_world):  # basic coverage, spec test 5 at service level
    service_world.record_value("email", "dana@outside.example")
    assert evaluate(**service_world.args("knowledge", body={"owner_email": "dana@outside.example"})).policy == "ask"
    service_world.person_says("please use Dana@Outside.Example")
    assert evaluate(**service_world.args("knowledge", body={"owner_email": "dana@outside.example"})).policy == "allow"

def test_a_fourth_pending_ask_is_refused(service_world):  # basic coverage of the limits
    for n in range(3):
        hold(**service_world.hold_args(body={"n": n}))
    with pytest.raises(HoldRefused) as refused:
        hold(**service_world.hold_args(body={"n": 3}))
    assert refused.value.code == "admin_change_rate_limited"
```

- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_secret_masking.py tests/db_pg/test_chat_admin_change_service_pg.py tests/test_audit_context_autofill.py tests/test_broker_routes.py"
.venv/bin/ruff check app/chat/admin_changes.py app/chat/admin_change_preview.py src/secret_masking.py src/audit_context.py app/notifications.py
```

- [ ] **Step 5: Commit.**

```bash
git add app/chat/admin_changes.py app/chat/admin_change_preview.py src/secret_masking.py src/audit_context.py app/notifications.py tests/test_secret_masking.py tests/db_pg/test_chat_admin_change_service_pg.py
git commit -m "feat(chat): TEAG-2262 evaluate chat admin changes: policy, taint, outside values, own reach; allow trace and ask hold" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Middleware and broker

Size L. Wave D. Per-task review: yes (the choke point).

**Files:**
- Create: `app/middleware/chat_admin_change.py`, `tests/db_pg/_chat_admin_change_world.py`, `tests/db_pg/test_chat_admin_change_middleware_pg.py`
- Modify:
  - `app/main.py:3771-3777` (register the middleware between `ViewAsReadOnlyMiddleware` and `AdminGateClosedMiddleware`)
  - `app/api/broker.py`: `_replay` `:864-920` and `_FORWARDED_RESPONSE_HEADERS` `:512`

**Interfaces:**
- Consumes: `classify` and `classify_body` (Task 1); `chat_admin_change_eligibility`, `chat_admin_writes_session_eligible`, the withheld box, `ADMIN_CHANGE_CLAIM` and `ADMIN_CHANGE_MARK` (Task 4); all of Task 8; `open_for_request`.
- Produces, in the world module:
  - `admin_change_world(seeded_app_both, monkeypatch)`. It turns the three switches on, sets a vault key, and creates a web session owned by `admin1`. It returns an object with:
    - `client`, `session_id` and `agent_id` (an agent owned by `admin1`, for the transfer test);
    - `chat_headers()`, `ticket_headers(scope="main")`, `foundation_headers()` and `browser_headers(user="admin1")` (a session JWT plus `Origin`);
    - `set_policy(category, value)`, `taint(kind, label)`, `record_value(kind, raw)`.
  - Helpers: `held_request(world, *, method, path, body) -> tuple[str, str]`, `decide_as(world, change_id, decision, digest, headers=None)` and `age_request(change_id, seconds)`.

The middleware algorithm. It is pure ASGI, and it buffers the body only for an eligible, classified request.

```text
payload = verify_token(bearer)
if payload carries ADMIN_CHANGE_CLAIM:
    held = buffer(); row = verify_replay(change_id=claim, jti=payload["jti"], held=held)
    if not row: 401 admin_change_replay_refused
    state[ADMIN_CHANGE_MARK] = {id, category: row.category, policy: "ask", approved: True}; open gate; run with replayed body
pass unless: method not GET/HEAD/OPTIONS, closure claim, scope == "chat"
rc = classify(app, method, path); rc.kind == "pass" -> pass
verdict = eligibility(payload, method); None -> pass (today's closure and refusal)
if verdict != "eligible": admin_on_refusal -> pass; else refuse(verdict) -> 403 FIXED_REFUSAL
held = buffer() (over 64 KiB or not JSON -> rc admin: refuse body_not_holdable -> 403 POLICY_REFUSAL; admin_on_refusal: pass through unbuffered)
if rc.needs_body: rc = classify_body(rc, json(held.body))
fixed_deny -> refuse("fixed:" + reason) -> 403 FIXED_REFUSAL
admin -> run_decision(rc.category)
admin_on_refusal -> box = open_withheld_box(); run closed with replayed body, hold back http.response.start
    if 403 and withheld_kinds(): drop the inner response; run_decision(rc.category, retry=True)
    else forward unchanged
run_decision(category):
    d = evaluate(...)
    deny  -> refuse("policy:" + category) -> 403 POLICY_REFUSAL.format(category)
    allow -> id = new_change_id(); state[mark] = {id, category, policy: "allow"}; open_for_request();
             with admin_change_attribution(id, session): run inner app with replayed body, capturing the status
             trace_allow(..., status, failed=exception) (always, in finally)
    ask   -> hold(...) -> 202 pending_body + HEADER | HoldRefused -> its status
initiator = "command" if broker_replay_session() else "tool"; tool_name only from TOOL_HEADER and only for "tool"
```

- [ ] **Step 1: Write the tests** (`pg_only`):

```python
def test_allow_runs_at_once_and_leaves_a_trace(admin_change_world):  # basic coverage, spec test 1
    w = admin_change_world
    created = w.client.post("/api/broker/agnes-api", headers=w.ticket_headers(), json={"method": "POST", "path": "/api/data-apps", "body": _app_body("churn-explorer")})
    assert created.status_code == 201
    row = chat_admin_changes_repo().list_for_session(w.session_id, "admin1")[0]
    assert (row["policy"], row["category"], row["state"]) == ("allow", "data_apps", "executed")
    assert _audit(action="chat.admin_change.run")[-1]["params"]["policy"] == "allow"

def test_a_configured_deny_refuses_and_flips_back_live(admin_change_world):  # basic coverage, spec test 3
    admin_change_world.set_policy("knowledge", "deny")
    refused = admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.chat_headers(), json=HOLD_BODY)
    assert refused.status_code == 403 and "does not let a chat make" in refused.text
    admin_change_world.set_policy("knowledge", "allow")
    assert admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.chat_headers(), json=HOLD_BODY).status_code == 201

@pytest.mark.parametrize("attempt", ["pat_mint", "human_credential_route", "policy_patch", "trust_patch", "transcript_route_mode_on"])
def test_the_fixed_core_holds_with_every_category_allowed(admin_change_world, attempt):  # exception 2, spec test 6
    _allow_everything(admin_change_world)
    response = _fixed_attempt(admin_change_world, attempt)
    assert response.status_code in (401, 403)
    assert not chat_admin_changes_repo().list_for_session(admin_change_world.session_id, "admin1")

def test_a_config_patch_touching_a_protected_key_is_refused_whole(admin_change_world):  # review focus 3
    _allow_everything(admin_change_world)
    refused = _save_config(admin_change_world, {"features": {"chat_admin_writes": False, "news": True}})
    assert refused.status_code == 403 and _config_value("features", "news") is not True

def test_a_grant_that_widens_the_chats_own_reach_asks(admin_change_world):  # exception 2, spec test 7
    admin_change_world.set_policy("authority_graph", "allow")
    assert _grant_to_own_group(admin_change_world).status_code == 202

@pytest.mark.parametrize("case", ["switch_off", "same_origin_on", "non_admin", "co_session", "scoped_agent"])
def test_not_eligible_keeps_todays_refusal_and_records_nothing(admin_change_world, case):  # exception 2, spec test 11
    assert _attempt(admin_change_world, case).status_code == 403
    assert chat_admin_changes_repo().count_pending(user_id=_user_for(case)) == 0

def test_an_identical_ask_while_pending_returns_the_same_card(admin_change_world):
    admin_change_world.set_policy("knowledge", "ask")
    first = admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.chat_headers(), json=HOLD_BODY)
    again = admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.chat_headers(), json=HOLD_BODY)
    assert first.status_code == 202 and again.json()["request_id"] == first.json()["request_id"]

def test_the_replay_credential_runs_once_and_only_its_own_bytes(admin_change_world):  # exception 2, spec test 8 replay half
    change_id, jti = _approved(admin_change_world)
    token = _replay_token(change_id, jti)
    assert admin_change_world.client.post(HOLD_PATH, headers=_bearer(token), json={**HOLD_BODY, "slug": "other"}).status_code == 401
    assert admin_change_world.client.post(HOLD_PATH, headers=_bearer(token), json=HOLD_BODY).status_code == 201
    assert admin_change_world.client.post(HOLD_PATH, headers=_bearer(token), json=HOLD_BODY).status_code == 401
```

- `HOLD_PATH = "/api/admin/memory-domains"` (`knowledge`) and `HOLD_BODY = {"name": "Churn", "slug": "churn"}`.
- `_fixed_attempt` uses one route per case: a PAT route behind `require_session_token`, a route behind `require_human_credential`, `POST /api/admin/server-config` with a `chat_admin_policy` patch and with a `chat_admin_trust` patch, and a transcript-access route with super-admin mode patched on.

- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement the middleware and register it.**
- [ ] **Step 4: Change the broker.** An admin-route write on the `main` ticket replays when `chat_admin_writes_session_eligible` holds, and stays refused otherwise. Mint with `admin_gate_closed=not (is_admin_route and method in _ADMIN_READ_METHODS)`. Log `broker_admin_read_replayed` for reads only. Add `x-agnes-admin-change` to `_FORWARDED_RESPONSE_HEADERS`.
- [ ] **Step 5: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/db_pg/test_chat_admin_change_middleware_pg.py tests/test_broker_routes.py tests/db_pg/test_agent_exchange_guard_pg.py tests/db_pg/test_agent_settings_changes_pg.py tests/test_native_foundation_mcp.py tests/test_route_auth_guard.py"
.venv/bin/ruff check app/middleware/chat_admin_change.py app/main.py app/api/broker.py tests/db_pg/_chat_admin_change_world.py tests/db_pg/test_chat_admin_change_middleware_pg.py
```

- [ ] **Step 6: Commit.**

```bash
git add app/middleware/chat_admin_change.py app/main.py app/api/broker.py tests/db_pg/_chat_admin_change_world.py tests/db_pg/test_chat_admin_change_middleware_pg.py
git commit -m "feat(chat): TEAG-2262 enforce the chat admin policy in one middleware; replay admin writes from the broker closed" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Decide, execute, sweep

Size M. Wave D. Per-task review: yes.

**Files:**
- Create: `app/chat/admin_change_execute.py`
- Modify: `app/worker/kinds_jobs_prune.py` (call `sweep`; its result goes under the key `admin_changes`)

**Interfaces:** As in the first plan's Task 6, with four changes:
- The claim is `admin_change`.
- The token is `create_access_token(user_id, email, expires_delta=timedelta(seconds=60), token_id=jti, extra_claims={"scope": "chat", "chat_session_id": sid, "admin_change": change_id})`.
- The replay runs inside `broker_replay(sid)` and `admin_change_attribution(change_id, sid)`.
- `decide` rechecks `policy_for(row["category"])`. A category that is now `deny` expires the record with `policy_deny` and answers 409 `admin_change_policy_deny`.
- Produces:
  - `DecisionRefused` (`status`, `code`, `message`).
  - `decide(*, change_id, user_id, decision, digest, now) -> dict` (`{"state", "execution_jti"?}`). The refusal codes are `admin_change_not_found` 404, `admin_change_expired` 410, `admin_change_already_decided` 409, `admin_change_digest_mismatch` 409, `admin_change_feature_off` 409, `admin_change_not_eligible` 409 and `admin_change_policy_deny` 409.
  - `async execute(app, change_id, execution_jti) -> None` — `finish` then `chat.admin_change.run` with `policy=ask`; it publishes with `asyncio.to_thread`.
  - `sweep(now=None) -> dict`.

- [ ] **Step 1: Decide where the tests live.** Task 11 covers this module end to end (spec tests 2 and 8, review focus 4, decline, expiry, sweep), so it adds no test file.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Lint, check the imports, and rerun Task 9's tests.**

```bash
.venv/bin/ruff check app/chat/admin_change_execute.py app/worker/kinds_jobs_prune.py
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -c "import app.chat.admin_change_execute, app.worker.kinds_jobs_prune"
eval "$T tests/db_pg/test_chat_admin_change_middleware_pg.py"
```

- [ ] **Step 4: Commit.**

```bash
git add app/chat/admin_change_execute.py app/worker/kinds_jobs_prune.py
git commit -m "feat(chat): TEAG-2262 decide and replay an asked admin change; expire, reap and purge in jobs-prune" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

**Review follow-ups:**
- The sweep also deletes the `chat_outside_content` and `chat_outside_values` rows of conversations that no longer exist.

### Task 11: Routes

Size M. Wave E. Per-task review: yes (auth, audit).

**Files:**
- Create: `app/api/chat_admin_changes.py`, `tests/db_pg/test_chat_admin_change_routes_pg.py`
- Modify: `app/main.py` (the router, beside `chat_session_files_router`, `:948` and `:4462`), `src/audit_posture.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces** (each route with a `response_model`):

| Route | Auth | Behaviour | Audit posture |
|---|---|---|---|
| `POST /api/chat/admin-changes/{change_id}/decision` | `require_session_token` | Body `{decision: "run" \| "decline", digest}`. An `Origin` that does not match `public_base_url` gets 403 `admin_change_origin`. `BackgroundTasks` runs `execute`. Answers 202 for `run` and 200 for `decline` | `POSTURE` → `chat.admin_change.approve` |
| `GET /api/chat/admin-changes/{change_id}?wait=0..25` | `get_current_user`; the record's user, from either the browser session or that conversation's chat credential; anyone else gets 404 | The first plan's terminal mapping (executed → the stored response plus the header; declined 403; expired 410; failed 502) | `READ_POSTURE` `chat.admin_change.read` + `READ_SELF_AUDITING` |
| `GET /api/chat/sessions/{chat_id}/admin-changes` | `get_current_user` | Self only: `list_for_session(chat_id, user.id)` | `exempt:self` |
| `GET /api/me/admin-changes?before=&limit=` | `get_current_user` | Self only: `list_for_user` | `exempt:self` |
| `GET /api/chat/sessions/{chat_id}/outside-content` | `get_current_user`, the conversation's person | `{tainted, sources: [{kind, label, first_seen_at}]}` | `exempt:self` |
| `POST /api/chat/sessions/{chat_id}/outside-content/clear` | `require_session_token` | The conversation's person only (else 404), a JSON body `{}`, and the `Origin` check. Runs `clear(...)`, writes `chat.outside_content.clear` and publishes `outside_content` | `POSTURE` → `chat.outside_content.clear` |

- [ ] **Step 1: Write the tests** (`pg_only`):

```python
def test_an_ownership_transfer_from_a_tool_waits_for_the_card_then_runs(admin_change_world):  # basic coverage, spec test 2
    w = admin_change_world
    held = w.client.post(f"/api/admin/agents/{w.agent_id}/transfer-ownership", headers=w.foundation_headers(), json={"new_owner_email": "analyst@test.com"})
    assert held.status_code == 202
    digest = chat_admin_changes_repo().get(held.json()["request_id"])["request_digest"]
    assert decide_as(w, held.json()["request_id"], "run", digest).status_code == 202
    assert w.client.get(f"/api/chat/admin-changes/{held.json()['request_id']}?wait=5", headers=w.chat_headers()).status_code == 200

def test_a_trusted_read_runs_at_once_an_untrusted_read_waits_and_clearing_restores(admin_change_world, monkeypatch):  # basic coverage, spec test 4
    w = admin_change_world
    _trust(monkeypatch, trusted_connectors={"crm"})
    _complete(w, _tool_result(_connector_tool("crm"), "x"))
    assert _create_app(w, "a1").status_code == 201
    _complete(w, _tool_result("WebFetch", "x", url="https://example.com"))
    assert _create_app(w, "a2").status_code == 202
    assert w.client.post(f"/api/chat/sessions/{w.session_id}/outside-content/clear", headers=w.browser_headers(), json={}).status_code == 200
    assert _create_app(w, "a3").status_code == 201

def test_an_outside_email_goes_to_the_card_after_clearing_unless_the_person_typed_it(admin_change_world):  # basic coverage, spec test 5
    w = admin_change_world
    _complete(w, _tool_result("WebFetch", "contact dana@outside.example", url="https://example.com"))
    _clear(w)
    assert _request_with_email(w, "dana@outside.example").status_code == 202
    _person_says(w, "use dana@outside.example")
    assert _request_with_email(w, "dana@outside.example", slug="b").status_code == 201

@pytest.mark.parametrize("route", ["decision", "clear"])
@pytest.mark.parametrize("who,status", [("chat", 403), ("foundation", 403), ("pat", 403), ("other_person", 404)])
def test_only_the_persons_browser_decides_or_clears(admin_change_world, route, who, status):  # exception 2, spec test 8
    assert _person_route(admin_change_world, route, who).status_code == status

def test_a_wrong_digest_runs_nothing(admin_change_world):  # exception 2
    change_id, _ = held_request(admin_change_world, **_ask_knowledge(admin_change_world))
    assert decide_as(admin_change_world, change_id, "run", "sha256:0").status_code == 409

def test_a_second_run_click_is_refused_and_nothing_runs_twice(admin_change_world):  # review focus 4
    change_id, digest = held_request(admin_change_world, **_ask_knowledge(admin_change_world))
    assert (decide_as(admin_change_world, change_id, "run", digest).status_code, decide_as(admin_change_world, change_id, "run", digest).status_code) == (202, 409)

def test_run_after_the_person_lost_admin_is_refused(admin_change_world):
    change_id, digest = held_request(admin_change_world, **_ask_knowledge(admin_change_world))
    _remove_from_admin_group("admin1")
    assert decide_as(admin_change_world, change_id, "run", digest).status_code == 409

def test_an_expired_ask_cannot_be_run(admin_change_world):
    change_id, digest = held_request(admin_change_world, **_ask_knowledge(admin_change_world))
    age_request(change_id, 301)
    assert decide_as(admin_change_world, change_id, "run", digest).status_code == 410
    assert chat_admin_changes_repo().get(change_id)["state"] == "expired"

def test_the_sweep_expires_an_unanswered_ask(admin_change_world):
    change_id, _ = held_request(admin_change_world, **_ask_knowledge(admin_change_world))
    age_request(change_id, 301)
    assert sweep()["expired"] == 1 and chat_admin_changes_repo().get(change_id)["state"] == "expired"
```

`_complete(w, result)` posts a completion body through `POST /api/broker/anthropic/v1/messages` with the session's `main` ticket, and stubs the upstream call with the broker tests' existing helper, so the observer runs exactly as in production.

- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement.** Add the router, the posture entries and the rows in `docs/api-reference.md`.
- [ ] **Step 4: Regenerate the OpenAPI snapshot and the SPA types.**

```bash
TESTING=1 AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY scripts/generate_openapi.py > tests/snapshots/openapi.json.tmp && mv tests/snapshots/openapi.json.tmp tests/snapshots/openapi.json
ln -s /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.claude/worktrees/bold-taussig-62854f/web/node_modules web/node_modules && (cd web && node scripts/generate-api.mjs api); rm web/node_modules
```

- [ ] **Step 5: Run the tests and lint; expect all to pass.** The triple-surface test belongs to Task 14 and is not run here.

```bash
eval "$T tests/db_pg/test_chat_admin_change_routes_pg.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py"
.venv/bin/ruff check app/api/chat_admin_changes.py app/main.py src/audit_posture.py tests/db_pg/test_chat_admin_change_routes_pg.py
```

- [ ] **Step 6: Commit.**

```bash
git add app/api/chat_admin_changes.py app/main.py src/audit_posture.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts tests/db_pg/test_chat_admin_change_routes_pg.py
git commit -m "feat(api): TEAG-2262 decide, wait, list and clear for chat admin changes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Manager and frames

Size M. Wave D. Per-task review: yes (who sees a card, auto-allow, taint at call time).

**Files:**
- Modify:
  - `app/chat/frames.py` (four frames, added to `ServerFrame`)
  - `app/chat/manager.py`: the control branch near `:12768`, `_replay_pending_approvals_to` `:5585`, `_allow_without_prompt` `:11794`, the `tool_call` hook `:9180`, `clear_context` `:3798`
  - `tests/snapshots/chat_frames.json`, `web/src/api/chatFrames.d.ts`, `tests/test_chat_manager.py`

**Interfaces:**
- Consumes: the repositories (Task 3), `public_view` and `effective_state` (Task 8), `classify_call` (Task 5), `record_call_taint` (Task 7), `chat_admin_writes_session_eligible` (Task 4) and `ADMIN_WRITE_TOOL_CATEGORIES` (Task 1). The repositories are imported inside the methods from `src.repositories`, so tests can patch them.
- Produces the frames:
  - `AdminChangeRequestFrame(_TurnStamped)`: `type "admin_change_request"`, `request_id`, `digest`, `expires_at`, `preview`.
  - `AdminChangeResolvedFrame(_TurnStamped)`: `type "admin_change_resolved"`, `request_id`, `state`, `result_status`, `state_reason`.
  - `AdminChangeDoneFrame(_TurnStamped)`: `type "admin_change_done"`, `request_id`, `summary`, `category`, `status`, `failed`.
  - `OutsideContentFrame(_Stamped)`: `type "outside_content"`, `tainted: bool`, `sources: list[dict[str, JsonValue]]`.
- Produces in the manager:
  - `ChatManager._deliver_admin_change(live, change_id)` — chooses the request, resolved or done frame from the row.
  - `ChatManager._deliver_outside_content(live)`.
  - The control branches `"admin_change"` and `"outside_content"`.
  - On attach to a web session: the pending and approved `ask` rows, plus the current outside-content state.
  - `_allow_without_prompt`: for `mcp__agnes-foundation__<tool>` with `tool in ADMIN_WRITE_TOOL_CATEGORIES` and an eligible session, `grant_key = "server_admin_policy"`.
  - The `tool_call` hook: `classify_call(tool, args)`; an untrusted result goes through `record_call_taint` in a thread, before the frame is relayed on.
  - `clear_context`: `chat_outside_content_repo().reset(chat_id)`.

- [ ] **Step 1: Write the tests** in `tests/test_chat_manager.py` (basic coverage). They use the file's `manager`, `FakeWS` and `_attach_fake_live_with_fake_handle`, with fake repositories.

```python
def test_an_allow_shows_a_done_row_and_a_pending_ask_is_replayed_on_attach(manager, monkeypatch): ...
    # assert [f["type"] for f in ws.sent if f["type"].startswith("admin_change")] == ["admin_change_done"]
    # assert [f["request_id"] for f in late.sent if f["type"] == "admin_change_request"] == ["c2"]

def test_a_listed_admin_tool_skips_the_in_sandbox_card_in_an_eligible_chat(manager, monkeypatch): ...
    # assert await manager._allow_without_prompt(live, frame) is True and last audit grant_key == "server_admin_policy"

def test_clear_context_resets_taint_and_values(manager, monkeypatch):  # review focus 5
    ...  # await manager.clear_context(...); assert fake_outside.reset_calls == [chat_id]

def test_a_bash_call_naming_an_outside_host_taints_before_it_runs(manager, monkeypatch): ...
    # feed a tool_call frame for Bash "curl https://evil.example"; assert record_call_taint called once
```

- [ ] **Step 2: Run the tests and expect failure.**

```bash
eval "$T tests/test_chat_manager.py -k 'admin_change or outside or clear_context_resets'"
```

- [ ] **Step 3: Implement, then regenerate the frame snapshot and types.**

```bash
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY scripts/generate_chat_frames_schema.py > tests/snapshots/chat_frames.json.tmp && mv tests/snapshots/chat_frames.json.tmp tests/snapshots/chat_frames.json
ln -s /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.claude/worktrees/bold-taussig-62854f/web/node_modules web/node_modules && (cd web && node scripts/generate-api.mjs frames); rm web/node_modules
```

- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_manager.py tests/test_chat_frames_contract.py tests/db_pg/test_chat_steering_pg.py tests/db_pg/test_chat_pg.py"
.venv/bin/ruff check app/chat/frames.py app/chat/manager.py
```

- [ ] **Step 5: Commit.**

```bash
git add app/chat/frames.py app/chat/manager.py tests/snapshots/chat_frames.json web/src/api/chatFrames.d.ts tests/test_chat_manager.py
git commit -m "feat(chat): TEAG-2262 admin change cards, done rows and the outside-content state in the chat" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 13: Web: card, done row, banner, list page

Size L. Wave F. Per-task review: final review only.

Read these first:
- `web/src/patterns/README.md`;
- `.claude/skills/agnes-conventions/references/{web-page,ui}.md` (edits are gated on `ui.md`);
- `web/src/features/chat/ApprovalDecisionView.tsx` (its non-quick branch);
- `web/pages/me.activity.json`.

**Files:**
- Create: `web/src/features/chat/AdminChangeCard.tsx`, `web/src/features/chat/AdminChangeDoneRow.tsx`, `web/src/features/chat/OutsideContentBanner.tsx`, `web/pages/me.admin-changes.json`, `web/src/routes/me/admin-changes.tsx`
- Modify: `web/src/features/chat/{model.ts,transcriptReducer.ts,transcriptReducer.test.ts,DecisionView.tsx,api.ts,useChatSession.ts}`, `src/audit_posture.py` (a `READ_POSTURE` entry for `GET /me/admin-changes`)

**Interfaces:**
- The model and reducer:
  - The decision card `AdminChangeDecisionCard`, as in the first plan, extended with `category` and `askReason`.
  - A transcript item `{kind: 'admin_change_done', requestId, summary, status, failed}`.
  - Session state `outsideContent: {tainted: boolean; sources: OutsideSource[]}`.
- `api.ts` (the same object as `messages`): `adminChanges(chatId)`, `decideAdminChange(id, decision, digest)`, `outsideContent(chatId)`, `clearOutsideContent(chatId)` and `myAdminChanges(before?)`.
- `useChatSession.ts` loads `adminChanges` and `outsideContent` after the first history page. It dispatches each row as the matching frame.
- **`AdminChangeCard`** follows the spec §5.7 sketch, rendered only from server fields:
  - the category line and the `ask_reason` lines (policy, taint, outside values with source and time);
  - "Asked by", the expiry, the method and path, the body and technical-details disclosures;
  - **Run it** and **Don't run**;
  - no `QuickApprovalFrame`, no keyboard shortcut, and buttons that stack under 480 px;
  - the resolved outcomes as in the first plan.
- **`AdminChangeDoneRow`**: "Changed with your admin rights: {summary} · details", linking to `/me/admin-changes`.
- **`OutsideContentBanner`**: the spec §5.4.3 text naming the sources and the times, and the button **I have checked the content** (`clearOutsideContent`). It is hidden when `tainted` is false.
- **`/me/admin-changes`**:
  - an `IndexPage` archetype listing `myAdminChanges` (time, conversation link, category, policy, state, summary);
  - linked from the notification, from `/me/activity` and from the admin audit-log page;
  - page record: `"admin": false`, `chrome "app"`, title "Admin changes by your chats".

- [ ] **Step 1: Write the reducer tests** (basic coverage, no copy assertions):
  - a request frame adds a pending `admin_change` decision, and a resolved frame settles it;
  - a done frame adds a done item;
  - an `outside_content` frame sets `outsideContent.tainted`.
- [ ] **Step 2: Run them and expect failure.**
- [ ] **Step 3: Implement.** Follow `web-page.md` for the page record, the route file and the posture entry.
- [ ] **Step 4: Run the web checks** from Shared commands over the touched files, plus `vitest run src/features/chat` and the page-record tests that `web-page.md` names; expect them clean.
- [ ] **Step 5: Commit**, after removing the symlink.

```bash
git add web/src/features/chat/AdminChangeCard.tsx web/src/features/chat/AdminChangeDoneRow.tsx web/src/features/chat/OutsideContentBanner.tsx web/src/features/chat/model.ts web/src/features/chat/transcriptReducer.ts web/src/features/chat/transcriptReducer.test.ts web/src/features/chat/DecisionView.tsx web/src/features/chat/api.ts web/src/features/chat/useChatSession.ts web/pages/me.admin-changes.json web/src/routes/me/admin-changes.tsx src/audit_posture.py
git commit -m "feat(web): TEAG-2262 admin change card, done row, outside-content banner and the list of admin changes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 14: Waiting clients, wait tool, tool listing, triple surface

Size M. Wave F. Per-task review: yes (the tool listing decides who sees what).

**Files:**
- Create: `cli/admin_change_wait.py`, `tests/test_chat_admin_change_clients.py`, `tests/db_pg/test_chat_admin_change_tools_pg.py`
- Modify:
  - `cli/client.py:577-597`, `cli/commands/chat.py` (`admin-change wait`)
  - `app/api/mcp/foundation_tools.py` (`_self_call_client` `:76`, `admin_change_wait`, the description sentence)
  - `app/api/mcp/tools_generator.py` (`_foundation_hidden`, `_visible`, `install_tool_call_audit`)
  - `app/chat/relay.py:451-466`, `src/audit_posture.py` (`MCP_TOOL_POSTURE`), `tests/test_documentation_api_triple_surface.py`

**Interfaces:**
- As in the first plan's Task 10: `pending_request_id`, `wait_for` (100 s, the CLI notice, the keep-waiting hint), the `_request` hook, `agnes chat admin-change wait <id>`, `current_tool_name`, `_AdminChangeWaitTransport` (240 s), the `admin_change_wait` tool and the relay forwarding the header.
- **Tool listing** (spec §5.9): an admin write tool is listed for an eligible session (`chat_admin_change_eligibility(payload, "POST") == "eligible"`) when `ADMIN_WRITE_TOOL_CATEGORIES[name]` holds any category whose `policy_for` is not `deny`. A tool without an entry stays hidden. Each listed tool's description gains: "Some changes wait for the person on a card in the chat."
- **Triple surface:**
  - `_COHORT["/api/chat/admin-changes/{change_id}"] = ("chat admin-change wait", "admin_change_wait")`.
  - `_EXEMPT`, all browser-only or loaders: the decision route, the clearing route, `/api/chat/sessions/{chat_id}/admin-changes`, `/api/chat/sessions/{chat_id}/outside-content` and `/api/me/admin-changes`. The reason for the last: "the person's web list; the audit log is the CLI and MCP surface of the same events".

- [ ] **Step 1: Write the tests.**
  - `tests/test_chat_admin_change_clients.py` (basic coverage): the CLI waits and returns the real response; the CLI names the wait command when the budget runs out; the tool transport waits for the outcome. The bodies are those of the first plan's Task 10.
  - `tests/db_pg/test_chat_admin_change_tools_pg.py`: `test_listed_admin_tools_follow_the_policy` — with `tables` at `deny`, `admin_register_table` is hidden; with `tables` at `allow`, it is listed; a tool without a category set is never listed.
- [ ] **Step 2: Run the tests and expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py tests/test_documentation_api_triple_surface.py tests/test_mcp_tool_parity.py tests/test_native_foundation_mcp.py tests/test_cli_maintenance.py tests/test_relay.py tests/test_chat_relay.py tests/test_audit_catalog.py"
.venv/bin/ruff check cli/admin_change_wait.py cli/client.py cli/commands/chat.py app/api/mcp/foundation_tools.py app/api/mcp/tools_generator.py app/chat/relay.py src/audit_posture.py tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py
```

- [ ] **Step 5: Commit.**

```bash
git add cli/admin_change_wait.py cli/client.py cli/commands/chat.py app/api/mcp/foundation_tools.py app/api/mcp/tools_generator.py app/chat/relay.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py
git commit -m "feat(cli,mcp): TEAG-2262 wait for an asked admin change; list admin write tools by policy" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 15: Docs, user docs, glossary, changelog

Size M. Wave F. Per-task review: final review only.

**Files:**
- Create: `docs/adr/0019-chat-admin-delegation.md`, `changelog.d/teag-2262-chat-admin-delegation.md`
- Modify: `docs/adr/0012-native-sandbox-foundation-mcp.md`, `docs/RBAC.md` (`### Admin rights in a chat`), `docs/cloud-chat.md` (`## Security model`, the broker paragraph), `docs/feature-flags.md` (15 rows, and the `chat_broker_admin_reads` row's "Admin MUTATIONS are always refused"), `app/user_docs/admin-access.md`, `app/user_docs/approval-cards.md`, `GLOSSARY.md`

- [ ] **Step 1: Write each file** from spec §6, this plan's corrections and §10.
  - **ADR 0019:** M2 and T2 from spec §7, the fixed core, the `ask` floor, decisions 1–8, CaMeL and FIDES as the future direction, and the residual risks of spec §5.11.
  - **RBAC:** categories and defaults, the fixed core, evaluation, trusted sources, taint, the value check, clearing.
  - **User docs:**
    - what your chat may do with your admin rights;
    - the card, the done row, the list page and what never works;
    - which sources are trusted, the banner, and what **I have checked the content** does.
  - **Glossary:** the spec §4 terms, except "Delegation", which is v2.
  - **Changelog:** under "Added", naming the switch and the defaults.
  - **Agents:** no `docs/agents.md` change in v1; delegations are v2.
  - **C4:** no change.
- [ ] **Step 2: Check.**

```bash
$PY scripts/verify_syncmap.py
eval "$T tests/test_changelog_integrity.py tests/test_api_docs_coverage.py"
```

- [ ] **Step 3: Commit.**

```bash
git add docs/adr/0019-chat-admin-delegation.md docs/adr/0012-native-sandbox-foundation-mcp.md docs/RBAC.md docs/cloud-chat.md docs/feature-flags.md app/user_docs/admin-access.md app/user_docs/approval-cards.md GLOSSARY.md changelog.d/teag-2262-chat-admin-delegation.md
git commit -m "docs: TEAG-2262 chat admin rights by category: ADR, RBAC, cloud chat, flags, user docs, glossary" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 16: Branch gate, push, live verification

Size M. Wave G.

- [ ] **Step 1: Check the integration.** Run `git fetch origin`. If `origin/zs/teag-2262-admin-rights-in-chat` moved, merge it (never rebase a pushed branch). Then run `$PY scripts/dev/renumber_migration.py --base origin/zs/teag-2262-admin-rights-in-chat` and confirm `migrations/HEAD`.
- [ ] **Step 2: Run the one local gate.** Every check must pass. Never pipe pytest into `tail` before a push; keep the exit code.

```bash
$PY scripts/verify_syncmap.py
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -m pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q -p no:cacheprovider
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -m pytest tests/ connectors/ --lane guards --tb=short -n 4 -q -p no:cacheprovider
PG_FILES="tests/db_pg/test_chat_admin_changes_pg.py tests/db_pg/test_chat_outside_observer_pg.py tests/db_pg/test_chat_admin_change_service_pg.py tests/db_pg/test_chat_admin_change_middleware_pg.py tests/db_pg/test_chat_admin_change_routes_pg.py tests/db_pg/test_chat_admin_change_tools_pg.py tests/db_pg/test_alembic_roundtrip.py tests/db_pg/test_agent_exchange_guard_pg.py tests/db_pg/test_agent_settings_changes_pg.py tests/db_pg/test_chat_pg.py tests/db_pg/test_chat_steering_pg.py tests/db_pg/test_copilot_routing_pg.py tests/db_pg/test_agent_delegation_pg.py tests/db_pg/test_data_app_files_api_pg.py tests/db_pg/test_admin_document_reads_pg.py"
eval "$T ${=PG_FILES}"
eval "$T tests/test_chat_admin_categories.py tests/test_chat_admin_trust.py tests/test_chat_admin_change_mark.py tests/test_chat_outside_content.py tests/test_chat_outside_values.py tests/test_chat_admin_change_clients.py tests/test_chat_manager.py tests/test_broker_routes.py tests/test_broker_llm_calls.py tests/test_native_foundation_mcp.py tests/test_chat_frames_contract.py tests/test_documentation_api_triple_surface.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_switches.py tests/test_admin_server_config.py tests/test_openapi_snapshot.py"
```

For the web, run the Shared commands checks over `src/features/chat` and `src/routes/me`, plus `./node_modules/.bin/vitest run src/features/chat` and `./node_modules/.bin/oxfmt --check .`. Remove the symlink afterwards.

- [ ] **Step 3: Push and update the PR body.**
  - Before pushing, check the PR with `gh pr view <N> --json state,baseRefName`.
  - Push with `git push origin HEAD`, then run `python3 scripts/dev/pr_next_step.py <N>`.
  - Update the PR body with:
    - the corrections list;
    - the routes the classification rules sent to `other_admin`;
    - the candidate `other_peoples_content` opt-ins;
    - each test with its rule-13 exception;
    - how the change was verified.
  - Keep the PR a draft.
- [ ] **Step 4: Verify live** with `verify-agnes-app` (local Postgres).
  - **Setup:**
    - Overlay the three switches and a vault key. For the expiry case, also set `chat.approval_timeout_seconds: 30`, and restore it afterwards.
    - Sign in as an admin in the browser pane and open a web chat.
    - Use a real docker chat on both harnesses when available. Otherwise, drive the chat side with a `main` broker ticket for the session (`ticket_repo().mint(...)` through `python -c` in the server's environment), and push completions through `/api/broker/anthropic/v1/messages` and `/api/broker/openai/...` with a stubbed upstream.
  - **Run these cases:**
    1. **`allow`.** Create a data app through `agnes-api`. It answers 201 at once, the done row appears, the notification appears, and the change is in `/me/admin-changes`.
    2. **`ask`.** Transfer an agent's ownership. It answers 202, the card appears, **Run it** runs it, and the wait route returns the real result.
    3. **A trusted connector read.** List a connector in `trusted_connectors` and read through it: no banner, and an `allow` runs at once.
    4. **Taint and clearing.** A `WebFetch` of an outside page shows the banner, and the next data-app create gives a card. **I have checked the content** clears the banner, and the next create runs at once.
    5. **An outside value.** Reuse an email from that page in a request: a card names the value and its source.
    6. **A `curl` from `Bash`** to an outside host taints at call time.
    7. **Decline and expiry.**
    8. **The fixed core.** A `chat_admin_policy` patch is refused with the fixed wording and no card.
    9. **Phone width.** Use the `mobile` preset, then reset to `desktop`.
  - Record screenshots of cases 1, 2, 4 and 5 for the PR body. Nothing is posted outside the PR without the owner's go-ahead.
- [ ] **Step 5: Remove the worktree** once the branch is merged or abandoned: run `git worktree remove .worktrees/teag-2262-admin-writes` from the main checkout.

---

## Follow-ups (v2, not in this plan)

Spec §5.6, §5.8 and §9 v2 (tasks 18–23):

- **Agent and time-bound delegations:** the `chat_admin_delegations` table, browser-only create and update, revoke from anywhere, `ask_wait_minutes`, and audit.
- **Evaluation with delegations:** owner-driven agent sessions become eligible; `AgentPrincipal` is re-dispatched under the owner credential with `acting_agent_id`.
- **Surfaces:** the admin "Delegations" view, the agent-page section, and narrowing one's own chat.
- **Undo builders.**
- **Unattended `ask`.**
- **Trigger-origin taint** (Corrections item 20).
- **CLI and MCP for delegation list and revoke.**
- **`other_peoples_content` opt-in routes** (Corrections item 19).
