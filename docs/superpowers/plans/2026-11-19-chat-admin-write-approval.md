# Server-side approval of admin writes from a chat — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin's own web chat may ask for an admin write. The server holds it and shows the exact request on a card. It runs the stored bytes with the person's admin rights only after the person clicks **Run it** in their own browser session.

**Architecture:** One pure-ASGI middleware sits just inside `AdminGateClosedMiddleware`. It classifies every eligible chat write against an exact posture table, holds it in a Postgres record (encrypted bytes, server-rendered preview), and answers `202`. A browser-only decision route approves the record. A background task then replays the stored request in-process under a single-use, digest-bound credential, and the middleware verifies that credential. Frames, a long-poll wait route and client-side waiters carry the outcome back to the card and to the chat.

**Tech Stack:** FastAPI/Starlette ASGI, SQLAlchemy + Alembic (Postgres only), httpx (`ASGITransport`, `MockTransport`), the coordination backend (pub/sub, kv, inbound stream), Typer CLI, React + AIKit (`@keboola/design`), vitest.

**Spec:** [`docs/superpowers/specs/2026-11-19-chat-admin-write-approval-design.md`](../specs/2026-11-19-chat-admin-write-approval-design.md). Its §10 holds the owner's binding decisions. Read the spec together with this plan.

**Branch and PR:** branch `zs/teag-2262-chat-admin-write-approval`, worktree `.worktrees/teag-2262-admin-writes`, stacked on draft PR #7803 (base `zs/teag-2262-admin-rights-in-chat`). The PR is a draft with `Tracker: Linear TEAG-2262` and the body footer `🤖 Generated with [Claude Code](https://claude.com/claude-code)`. Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage explicit paths only. Never `git add -A`, never a bare `git stash`, never create a `.venv`.

## Global Constraints

- No comments, `TODO`s or commented-out code on added or changed lines. The why goes in the PR body (rule 2).
- New state is Postgres-only: one Alembic revision, `src/repositories/chat_admin_change_requests_pg.py`, and the factory `chat_admin_change_requests_repo()`. DuckDB has no holds; the predicate checks `use_pg()` (rule 4).
- No new setting or environment variable (rule 5). The expiry is `chat.approval_timeout_seconds` (default 300 s), read through `app.chat.tool_runtime.chat_config()`. Limits are constants.
- The switch, verbatim from spec §6: `Switch(name="chat_admin_writes", purpose="rollout", default=False, issue=<this PR's number>, introduced=<the day the switch is added>, config_keys=("features", "chat_admin_writes"), env_var="", kind="bool", effect="live", category="product", editable=True)`.
  - It requires `chat_admin_reads` and `chat_broker_admin_reads`.
  - It is read on every request.
  - It stays out of the remote sweep and appears in the server settings layout.
- The never list (owner decision 1, confirmed in full): the authority graph, accounts, secrets and sign-in, instance configuration and switches (this feature's own included), the audit trail, bulk deletes, and everything never by construction. Ownership transfers are `never` in v1 with the reason `ownership_transfer`, to revisit later (decision 2).
- Same-origin apps (decision 5): turning `chat_admin_writes` on while `data_apps.allow_same_origin` is on is refused with a plain reason. A request that would be held while both are on is refused.
- Outside-content warning (decision 4): the card says "This chat read content from outside Agnes in this turn" when the turn used web fetch, search, a connector or a mailbox tool.
- Kai engine chats are out of scope. These sessions never become eligible (`is_own_web_chat`): Slack, Teams, co-sessions, channel threads, delegated, action-mode and workflow-step sessions, and agent sessions other than the person's own unrestricted agent.
- Limits:
  - At most 3 pending requests per conversation, 10 per person, and 20 holds per conversation per hour.
  - A request whose digest was declined in the last 10 minutes is refused; after 3 declines in a conversation, new holds there pause for 30 minutes.
  - The request body is at most 64 KiB and JSON or empty. The stored result is at most 1 MiB, with a truncation flag, and is purged 1 hour after the terminal state.
  - An `approved` request with no result after 5 minutes becomes `failed` with `outcome_unknown`.
  - The replay credential lives 60 s; the replay times out after 120 s.
- Copy fixed by the spec, used verbatim:
  - the 202 `message`: "This admin change waits for the person to run or decline it on a card in the chat. Do not retry it or look for another way to make it."
  - the decline answer: "The person declined. Do not ask again unless they ask you to."
  - the never sentence: "This cannot be done from a chat, even with your approval."
  - the CLI notice: "Waiting for you to run or decline this admin change in the chat (expires HH:MM)…"
  - the tool description sentence: "In a chat this waits for the person to run it on a card."
  - the outside-content warning above.
- Names:
  - header `X-Agnes-Admin-Change: <id>`
  - audit actions `chat.admin_change.{request,refuse,approve,decline,expire,run,read}`
  - frames `admin_change_request` and `admin_change_resolved`
  - glossary term "Admin change request", never "approval"
- Tests are the exception (rule 13). Each new test names its exception in the PR body: basic coverage of the new feature, exception 2 (security), exception 3 (concurrency) or exception 5 (sweep guard). API tests use `shared_app`, `seeded_app` or `seeded_app_both`. The web tests make no copy or markup assertions.
- Pace (CLAUDE.local combined mode):
  - Per task, run only the test files the task touches, plus `ruff`. Web tasks run `tsc`, `vitest` on the touched paths, `eslint` and `oxfmt`.
  - Only logic tasks get a per-task review; they are marked.
  - One local gate for the whole branch (Task 12) runs before the first code push. The stacked PR runs no full CI.

## Corrections to the design found against the code

Each item is decided here, and every task already follows it.

1. **The header never reaches the in-sandbox CLI.**
   - `broker._to_response` forwards only `retry-after` and `anthropic-ratelimit-*` (`_FORWARDED_RESPONSE_HEADERS`, `app/api/broker.py:511`).
   - The sandbox relay writes only `Content-Type`, `x-should-retry` and `x-agnes-budget-refusal` (`app/chat/relay.py:451-466`).
   - So the CLI keys on `202` plus the body `status == "admin_change_pending"`. The broker (Task 5) and the relay (Task 10) also forward the header, for scripts.
   - A spoofed body is harmless: the waiter only polls a route that answers 404 for anything that is not this chat's own request.
2. **Glob rules cannot make the table total.** With `path_template_glob`, a new route under an existing prefix silently inherits `hold`. The table instead uses exact `"METHOD /template"` keys, as `src/audit_posture.py` does. Measured on this branch: 434 admin-gated mutating (method, path) pairs, of which 147 are never by construction, which leaves 287 to classify.
3. **By-construction `never` is wider than §5.1 lists.**
   - Add `require_own_person_credential` (`app/auth/dependencies.py:960`, which wraps `_refuse_sandbox`) and `require_super_admin_not_agent_token`.
   - Some handlers refuse a chat credential inline (`app/api/admin_graph.py:186,246`, `app/api/data_apps.py:3737`), which dependency introspection cannot see. The guard scans endpoint source for `refuse_agent_surface_credential(`, `_refuse_sandbox(` and `person_agent_credential(`, and forbids `hold` on such routes.
4. **The middleware answers `never`, not the route.** A route's own refusal cannot carry "even with your approval" unless its response is rewritten. For an eligible request, the middleware answers 403 itself and the route never runs.
5. **The broker keeps today's refusal for sessions that are not eligible.** Replaying every admin-route write with the switch on would turn `admin_mutations_require_interactive_auth` into the route's own 403 for non-admins, but test 7 asks for today's 403. The broker therefore replays an admin-route write only when `chat_admin_writes_session_eligible(session_id, user_id)` holds.
6. **The withheld note sits in `can_access`, not in `elevation_paused`.**
   - `elevation_paused` does not know the resource type; `can_access`'s god-mode branch does.
   - `require_admin` refuses on `user["admin_gate_closed"]` before `is_user_admin` runs, so it notes too.
   - `app/auth/elevation.py` does not change.
7. **The card cannot compose `QuickApprovalFrame` or `ApprovalDecisionView`.** `QuickApprovalFrame` calls `useQuickCardFocus(ref)` unconditionally, which arms keyboard quick-approve, and `ApprovalDecisionView` is typed to `ApprovalCard`. Build the card from `ChatCardEyebrow`, AIKit `ToolCallApproval`, `FactList`, `DetailsToggle` and `CodeBlock`; the non-quick branch of `ApprovalDecisionView` is the model.
8. **Execution runs in FastAPI `BackgroundTasks`, not in a self-tracked asyncio task.**
   - Starlette runs the background task after the 202 is sent, inside the same request lifecycle.
   - A bare asyncio task would be cancelled together with `TestClient`'s per-request portal, and the shared test client refuses a lifespan.
   - The 5-minute reaper still covers a crash.
9. **Migration base.** `origin/main`'s `migrations/HEAD` is `0593_directory_names`, while this stacked branch is at `0586_session_analysis_snapshots`. Chain the new revision to 0586 as `0587_chat_admin_change_requests` and renumber with `--base origin/zs/teag-2262-admin-rights-in-chat`. The script's default `--base origin/main` would re-parent onto revisions the branch does not have.
10. **"The existing scheduler maintenance pass" is `jobs-prune`** (hourly, `app/worker/kinds_jobs_prune.py`). The sweep piggybacks on it. No new job kind is added, because a new kind would need a `JOB_POSTURE` row and a schedule.
11. **No public key-based masker exists.** `src/secret_masking.py::_is_credential_name` is private, and `approval_actions.mask_secret_arguments` is a per-tool allowlist. Add `mask_credential_fields`.
12. **Nothing records per-turn tool use across processes,** which decision 4 needs. The manager's `tool_call` hook marks a coordination key, and the hold reads it.
13. **The state machine needs extra columns and one naming fix.**
    - `finished_at` drives the purge clock.
    - `result_read_at` makes `chat.admin_change.read` audit once.
    - `result_truncated` flags a capped result.
    - The session list route uses `{chat_id}`, like every other `/api/chat/sessions/...` route.
14. **`POST /api/jobs` is `never:bulk_delete`.** It enqueues any job kind, including the purge kinds, so the card cannot show what would be lost.

## Review Focus

1. **The chat retries an identical write while its card is pending** (a CLI network retry, or the model re-running a script). Expect one card and the same `request_id`, never a second record. Test: Task 5 `test_an_identical_request_while_pending_returns_the_same_card`.
2. **Run is clicked twice, or in two tabs.** Expect the write to run once and the second click to get `409 admin_change_already_decided`. Test: Task 7 `test_a_second_run_click_is_refused_and_nothing_runs_twice`, plus Task 2's repository race.
3. **A `DELETE` with no body, and a write with a query string.** Expect both to hold, the digest to cover the raw query, and the replay to send exactly that query with an empty body. Test: Task 7 `test_an_empty_delete_holds_and_replays_with_its_query`.
4. **The person loses admin, or the conversation is archived, between the card and the click.** Expect the decision refused, nothing run, and the card resolved with the reason. Test: Task 7 `test_run_after_the_person_lost_admin_is_refused_and_nothing_runs`.
5. **The switch is turned off while a card is pending.** Expect the decision refused (`admin_change_feature_off`), the record expired with reason `feature_off`, and no new holds. Test: Task 7 `test_run_after_the_switch_went_off_is_refused`.

---

## Shared commands

Run from the worktree root. The interpreter path is session-scoped; if it is gone, use `.venv/bin/python` (the symlinked main venv) instead.

```bash
cd /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.worktrees/teag-2262-admin-writes
export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"
PY=/private/tmp/claude-501/-Users-zdeneksrotyr-Sources-VsCode-component-factory-tmp-oss--claude-worktrees-grpn-okta-finish-dd51a3/4615701f-773f-488b-b677-21c84bbd3800/scratchpad/venv/bin/python
T="AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -m pytest -q -p no:cacheprovider -n 4"
```

- Run a test set as `eval "$T <files>"`. `PYTHONPATH=$PWD` is required.
- In zsh, split a file list held in a variable with `${=FILES}`.
- Lint each task with `.venv/bin/ruff check <py files> && .venv/bin/ruff format <py files>`.

Web checks (Tasks 7, 8 and 9 regenerate or edit web files), without a fresh install:

```bash
ln -s /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.claude/worktrees/bold-taussig-62854f/web/node_modules web/node_modules
cd web && ./node_modules/.bin/tsr generate && ./node_modules/.bin/tsc --noEmit -p . && ./node_modules/.bin/vitest run <files> && ./node_modules/.bin/eslint <files> --max-warnings=0 && ./node_modules/.bin/oxfmt --check <files>
cd .. && rm web/node_modules   # before every commit
```

## File structure

| File | Task | Responsibility |
|---|---|---|
| `app/switches.py`, `app/api/server_config_layout.py`, `app/api/admin.py`, `tests/remote/test_admin_config.py` | 1 | Switch, settings field, same-origin refusal, remote-sweep exclusion |
| `app/auth/admin_routes.py` (new), `app/api/broker.py` (imports) | 1 | Route introspection moved out of the broker; `classify()` |
| `src/chat_admin_change_posture.py` (new) | 1 | Exact posture table, never reasons, held tool names |
| `src/audit_events.py` | 1 | Seven catalog entries |
| `tests/test_chat_admin_change_posture.py` (new) | 1 | Sweep guard (test 9) |
| `migrations/versions/0587_chat_admin_change_requests.py`, `migrations/shipped/…`, `migrations/HEAD`, `src/db_pg.py`, `src/repositories/chat_admin_change_requests_pg.py`, `src/repositories/__init__.py` | 2 | Table, model, repository, factory |
| `app/auth/admin_gate.py`, `app/auth/access.py` | 3 | Withheld box, eligibility predicates, constants |
| `app/chat/admin_change_requests.py` (new) | 4 | Hold service, digest, limits, replay verification, wait, publishing |
| `app/chat/admin_change_preview.py` (new) | 4 | Server-rendered card preview and describers |
| `app/chat/outside_content.py` (new) | 4 | Outside-content tool predicate and per-turn mark |
| `src/secret_masking.py`, `src/audit_context.py`, `app/notifications.py` | 4 | Key masker, replay attribution, inbox kind |
| `app/middleware/chat_admin_change.py` (new), `app/main.py` (middleware), `app/api/broker.py`, `app/auth/pat_resolver.py`, `app/auth/critical_actions.py` | 5 | The choke point |
| `tests/db_pg/_chat_admin_change_world.py` (new) | 5 | Shared PG fixtures and helpers for Tasks 5, 7 and 10 |
| `app/chat/admin_change_execute.py` (new), `app/worker/kinds_jobs_prune.py` | 6 | Decide, execute, sweep |
| `app/api/chat_admin_changes.py` (new), `app/main.py` (router), `src/audit_posture.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` | 7 | Three routes and their declarations |
| `app/chat/frames.py`, `app/chat/manager.py`, `tests/snapshots/chat_frames.json`, `web/src/api/chatFrames.d.ts`, `tests/test_chat_manager.py` | 8 | Frames, delivery, replay on attach, auto-allow, outside-content mark |
| `web/src/features/chat/{AdminChangeCard.tsx,model.ts,transcriptReducer.ts,DecisionView.tsx,api.ts,useChatSession.ts}` | 9 | Card and loader |
| `cli/admin_change_wait.py` (new), `cli/client.py`, `cli/commands/chat.py`, `app/api/mcp/foundation_tools.py`, `app/api/mcp/tools_generator.py`, `app/chat/relay.py`, `src/audit_posture.py` (MCP tool row), `tests/test_documentation_api_triple_surface.py` | 10 | Waiting clients, the wait tool, admin write tool listing |
| docs, user docs, glossary, changelog | 11 | As spec §6 |

## Waves (parallel groups)

| Wave | Tasks (parallel within a wave) | Why it waits for the previous wave |
|---|---|---|
| A | 1 (M), 2 (M), 3 (S) | Starts first; the three tasks touch disjoint files. Task 2 is the only task that touches `migrations/`. It writes its revision last within the task, and the integration step re-runs the renumber command |
| B | 4 (L) | Needs the table (2), the posture table and audit catalog (1), and the predicates (3) |
| C | 5 (L), 6 (L), 8 (M) | All consume Task 4. Task 5 owns `broker.py`, the middleware block of `main.py` and the resolver; Task 6 the execute module and jobs-prune; Task 8 the frames and the manager. Their files are disjoint |
| D | 7 (M) | Needs 5 (fixtures, middleware) and 6 (decide, execute). It touches the router block of `main.py`, a different hunk from Task 5 |
| E | 9 (M), 10 (M), 11 (M) | 9 needs the generated types from 7 and 8. 10 needs the wait route (7) and owns the triple-surface and MCP-tool posture edits. 11 is docs |
| F | 12 (M) | Branch gate, push, live verification |

Per-task review (logic): 1, 2, 3, 4, 5, 6, 7, 8, and 10, because the tool listing decides who sees what. Tasks 9 and 11 get only the final whole-branch review.

---

### Task 1: Switch, route classifier, posture table, audit catalog, guard

Size M. Per-task review: yes (authority).

**Files:**
- Create: `app/auth/admin_routes.py`, `src/chat_admin_change_posture.py`, `tests/test_chat_admin_change_posture.py`
- Modify:
  - `app/api/broker.py:140-192` (move the introspection out and re-import it)
  - `app/switches.py` (after `chat_admin_reads`)
  - `app/api/server_config_layout.py` (after `features.chat_admin_reads`)
  - `app/api/admin.py` (the validator, called at `:15209`)
  - `src/audit_events.py`, `tests/remote/test_admin_config.py`, `tests/test_admin_server_config.py`

**Interfaces:**
- Produces, in `app/auth/admin_routes.py`:
  - `ADMIN_PATH_PREFIX = "/api/admin/"`
  - `dependant_calls(dependant) -> set`, `route_depends_on(app, method: str, path: str, dependency) -> bool`, `route_requires_session_token(app, method, path) -> bool` and `route_requires_admin(app, method, path) -> bool`. Their bodies move verbatim from the broker's `_dependant_calls`, `_route_depends_on`, `_route_requires_session_token` and `_route_requires_admin`.
  - `NEVER_GATES: tuple = (require_session_token, refuse_agent_surface_credential, require_admin_not_agent_token, require_human_credential, require_own_person_credential, require_admin_all_surface, require_super_admin_not_agent_token, *SUPER_ADMIN_GATES)`
  - `@dataclass(frozen=True) class RouteClass: posture: Literal["hold", "hold_on_admin_refusal", "never", "pass"]; template: str | None; reason: str | None; admin_route: bool`
  - `classify(app, method: str, path: str) -> RouteClass`
- Produces, in `src/chat_admin_change_posture.py`:
  - `HOLD = "hold"`, `HOLD_ON_ADMIN_REFUSAL = "hold_on_admin_refusal"`, `NEVER_PREFIX = "never:"`
  - `NEVER_REASONS: frozenset[str] = {"accounts", "secrets", "instance_config", "audit_trail", "authority_graph", "bulk_delete", "ownership_transfer"}`
  - `POSTURE: dict[str, str]`, `HELD_TOOL_NAMES: frozenset[str]`
  - `posture_for(method: str, template: str) -> str | None`
- Produces, in `src/audit_events.py`: `chat.admin_change.request`, `.refuse`, `.approve`, `.decline`, `.expire`, `.run` (kind `mutation`) and `.read` (kind `read`).
- Produces, in `app/api/admin.py`: `_validate_chat_admin_writes(before: dict, prospective: dict) -> None`, which raises `_ai_routing_refusal("chat_admin_writes_same_origin_apps", "features.chat_admin_writes", <message>)`.

- [ ] **Step 1: Reserve the PR number.** The plan commit is already on the remote. Open the draft PR now so the switch can name it; a stacked PR runs no full CI. Write the body to a uniquely named file in your scratchpad first: a one-paragraph summary, `Tracker: Linear TEAG-2262`, "Stacked on #7803", "Implementation plan: docs/superpowers/plans/2026-11-19-chat-admin-write-approval.md", and the footer.

```bash
gh pr create --draft --base zs/teag-2262-admin-rights-in-chat --head zs/teag-2262-chat-admin-write-approval \
  --title "TEAG-2262: hold admin writes from a chat until the person runs them" --body-file <scratch body file>
```

- [ ] **Step 2: Write the guard** in `tests/test_chat_admin_change_posture.py` (exception 5, a sweep), using `shared_app`:

```python
def test_every_admin_write_route_has_a_posture(shared_app):
    missing = [key for key, by_construction in _admin_write_routes(shared_app) if not by_construction and posture_for(*key.split(" ", 1)) is None]
    assert not missing, f"classify these in src/chat_admin_change_posture.py: {missing}"

def test_no_hold_on_a_route_that_refuses_a_chat_by_construction(shared_app):
    bad = [key for key, by_construction in _admin_write_routes(shared_app) if (by_construction or _refuses_inline(shared_app, key)) and (posture_for(*key.split(" ", 1)) or "").startswith("hold")]
    assert not bad

def test_every_posture_names_a_live_route(shared_app):
    live = {key for key, _ in _all_write_routes(shared_app)}
    assert set(POSTURE) <= live, sorted(set(POSTURE) - live)

def test_hold_on_admin_refusal_routes_take_a_json_body(shared_app):
    for key, value in POSTURE.items():
        if value == HOLD_ON_ADMIN_REFUSAL:
            assert _json_body_route(shared_app, key), key

def test_never_reasons_come_from_the_closed_list():
    assert {v.removeprefix(NEVER_PREFIX) for v in POSTURE.values() if v.startswith(NEVER_PREFIX)} <= NEVER_REASONS

def test_held_tools_are_admin_write_tools():
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES
    assert HELD_TOOL_NAMES <= ADMIN_TOOL_NAMES
```

The helpers:
- `_admin_write_routes` yields `("METHOD /template", by_construction)` for every `APIRoute` × method in `POST/PUT/PATCH/DELETE` that is an admin route: its dependant tree has `require_admin`, a `SUPER_ADMIN_GATES` gate or `require_admin_all_surface`, or its path starts with `/api/admin/`. `by_construction` is true when any `NEVER_GATES` member is in `dependant_calls`.
- `_refuses_inline` is true when `inspect.getsource(route.endpoint)` contains `refuse_agent_surface_credential(`, `_refuse_sandbox(` or `person_agent_credential(`.
- `_json_body_route` is true when `route.body_field is not None` and the route has no `UploadFile` or `Form` parameter.

- [ ] **Step 3: Write the same-origin refusal test** in `tests/test_admin_server_config.py` (basic coverage of decision 5). Use the file's existing request and auth helpers, and keep these assertions:

```python
def test_admin_writes_from_chat_refuse_to_turn_on_with_same_origin_apps(seeded_app):
    client, admin = seeded_app["client"], seeded_app["admin_token"]
    on = client.post("/api/admin/server-config", headers=_auth(admin), json={"sections": {"data_apps": {"allow_same_origin": True}}})
    assert on.status_code == 200
    refused = client.post("/api/admin/server-config", headers=_auth(admin), json={"sections": {"features": {"chat_admin_writes": True}}})
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "chat_admin_writes_same_origin_apps"
```

- [ ] **Step 4: Run the new tests and expect failure** (`ModuleNotFoundError: src.chat_admin_change_posture`, and an unknown switch).

```bash
eval "$T tests/test_chat_admin_change_posture.py tests/test_admin_server_config.py -k 'posture or same_origin'"
```

- [ ] **Step 5: Move the introspection.**
  - Create `app/auth/admin_routes.py` with the four public functions, and delete their bodies from `app/api/broker.py`.
  - In the broker, import `from app.auth.admin_routes import dependant_calls as _dependant_calls, route_depends_on as _route_depends_on, route_requires_admin as _route_requires_admin, route_requires_session_token as _route_requires_session_token`. This keeps the broker names that `tests/test_session_only_credentials.py` and `tests/test_super_admin_transcript_gates.py` import.

- [ ] **Step 6: Write `classify`.** Match like `route_depends_on`: every `APIRoute` whose methods contain `method` and whose `path_regex` matches `path`, failing closed over all matches. Cache per `(method, route.path)` with `functools.lru_cache(maxsize=4096)`, keyed on the template, not the concrete path. The first rule that applies decides:
  1. Any match has a `NEVER_GATES` member → `never`, with the reason `by_construction`.
  2. Admin route, and `posture_for` returns `hold` → `hold`.
  3. Admin route, and `posture_for` returns `never:<r>` → `never`, with the reason `r`.
  4. Admin route with no entry → `never`, with the reason `unclassified` (fail closed).
  5. A route that is not an admin route, with a `hold_on_admin_refusal` entry → `hold_on_admin_refusal`.
  6. Anything else → `pass`.

- [ ] **Step 7: Fill `POSTURE`.**
  - Generate the 287 keys once with a scratch script over `_admin_write_routes`; do not commit the script.
  - Classify them with the ordered rules below; the first rule that matches wins.
  - Then read every `hold` key once.
  - A key the rules do not settle becomes `never` with the nearest reason, and the PR body lists it for the owner.
  - Group the keys by handler module in blocks separated by blank lines, with no comment lines.

| Order | Route pattern | Value |
|---|---|---|
| 1 | `POST /api/data-apps` | `hold_on_admin_refusal` (the only opt-in in v1) |
| 2 | Secrets and credentials: any template containing `/secret`, `-secrets` or `/oauth/`; `/api/admin/sso/*`; `validate-gws-credentials`; `artifact-guests/challenge-key/rotate`; `/auth/admin/tokens/*`; `/cli/auth/rescope-surface`; `data-apps/rotate-credentials`; `issue-connectors/{id}` PATCH; any `test` or `test-connection` route whose request model takes a credential or an endpoint field | `never:secrets` |
| 3 | `/api/users*`, `/api/admin/service-accounts*`, `/api/admin/users/{user_id}/*`, `agents/{id}/revoke-tokens`, `artifact-guests/end-sessions`, `google-chat/bindings/*`, `directory/sources/*`, `telemetry/identities/*` | `never:accounts` |
| 4 | `/api/admin/groups*`, `/api/admin/group-sources*`, `*/member-access`, `*/policy-tables/*`, `*/artifact-audience`, `semantic-coverage/drafter-access`, `*/acl-site-group-map`, `registry/{id}/policy/compile`, `/api/admin/data-packages*` | `never:authority_graph` |
| 5 | Outside connections: `/api/admin/mcp-sources*`, `/api/admin/source-connections*`, `/api/admin/mcp-tools*`, `sharepoint/connections/*/webhook`, any `test`, `send-test` or `otlp-test` route that sends to an outside host | `never:instance_config` |
| 6 | Instance-wide settings and content: `/api/marketplaces` POST, PATCH and DELETE and `plugins/*/enable` or `plugins/*/disable`; `/api/admin/initial-workspace` POST and DELETE; `prompts/{kind}` (every route but `preview`); `workspace-prompt-template` and `welcome-template` PUT and DELETE; `issue-triage/rubric`; `news/publish`; `news/unpublish/*`; `contributed-skills` POST; `store/import-bundle`; `store/entities/*/verification`; `store/submissions/*/override`; `upgrade-freeze`; `processes/*`; `doctor/new-instance`; `analytics/migrate` | `never:instance_config` |
| 7 | `run-audit-prune`, `run-retention-prune`, `ops-export/runs`, `telemetry/prune` | `never:audit_trail` |
| 8 | `*/gc`, `purge-trash`, `run-blocked-purge`, `facts/prune-excluded`, `facts/reset-no-claims`, `graph/records/*`, `POST /api/jobs` | `never:bulk_delete` |
| 9 | `certified-query-owners/*`, `metric-owners/*`, `store/entities/*/publisher` | `never:ownership_transfer` |
| 10 | Every other admin write route | `hold` |

- [ ] **Step 8: Fill `HELD_TOOL_NAMES`.** Sweep `ADMIN_TOOL_NAMES` minus the read-only tools. Keep a tool only when its body is a thin REST self-call and every route it calls is `hold` here. A tool that decides admin authority in-process stays out.
  - Start from `admin_register_table` and `semantic_source_add`.
  - `admin_job_enqueue` is out, because `POST /api/jobs` is `never`.
  - `admin_agents_transfer` is out, because transfers are `never`.

- [ ] **Step 9: Add the switch, the settings field, the remote-sweep exclusion, the validator and the catalog entries.**
  - `app/switches.py`: add the switch from Global Constraints, with `issue=<PR number from step 1>`. The description carries no tracker ids. It says:
    - what the chat can now do;
    - that every change waits for a card in the person's own web chat and runs only on **Run it**;
    - the never categories and the exclusions;
    - and ends with "Needs chat_admin_reads on and data_apps.allow_same_origin off. Off: admin changes from a chat are refused as before. Read on every request."
  - `app/api/server_config_layout.py`: add `"features.chat_admin_writes"` beside `features.chat_admin_reads`, with `area "chat"`, `group "Chat approvals"`, `tier "advanced"` and `control "toggle"`. The help text names both prerequisites.
  - `tests/remote/test_admin_config.py`: add `"chat_admin_writes"` to the exclusion dict, with a reason in the pattern #7803 used.
  - `app/api/admin.py`: `_validate_chat_admin_writes` refuses when `features.chat_admin_writes` becomes true in `prospective` while `data_apps.allow_same_origin` is true in `prospective`. The message is "Admin changes from a chat cannot be turned on while data apps run on the main origin (data_apps.allow_same_origin). Turn that off first." Call the validator after `_validate_chat_main(before, prospective)`.
  - `src/audit_events.py`: add the seven `AuditEvent` entries, with descriptions in the catalog's voice and no tracker ids.

- [ ] **Step 10: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_admin_change_posture.py tests/test_admin_server_config.py tests/test_session_only_credentials.py tests/test_super_admin_transcript_gates.py tests/test_switches.py tests/test_audit_catalog.py tests/test_server_config_layout.py tests/test_broker_routes.py"
.venv/bin/ruff check app/auth/admin_routes.py src/chat_admin_change_posture.py app/api/broker.py app/api/admin.py app/switches.py tests/test_chat_admin_change_posture.py
```

A `test_switches.py` failure about `issue` means step 1 was skipped.

- [ ] **Step 11: Commit.**

```bash
git add app/auth/admin_routes.py src/chat_admin_change_posture.py tests/test_chat_admin_change_posture.py app/api/broker.py app/switches.py app/api/server_config_layout.py app/api/admin.py src/audit_events.py tests/remote/test_admin_config.py tests/test_admin_server_config.py
git commit -m "feat(auth): TEAG-2262 classify admin writes for chat holds and add the chat_admin_writes switch" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Table, model and repository

Size M. Per-task review: yes (migration, state machine).

**Files:**
- Create: `src/repositories/chat_admin_change_requests_pg.py`, `migrations/versions/0587_chat_admin_change_requests.py`, `migrations/shipped/0587_chat_admin_change_requests`, `tests/db_pg/test_chat_admin_change_requests_pg.py`
- Modify: `src/db_pg.py` (model), `src/repositories/__init__.py` (`__all__`, a PG-only `_REGISTRY` entry, the factory), `migrations/HEAD`

**Interfaces:**
- Produces `chat_admin_change_requests_repo()`, which returns `ChatAdminChangeRequestsPgRepository(engine)` with:
  - `STATES = ("pending", "approved", "executed", "failed", "declined", "expired")` and `TERMINAL = ("executed", "failed", "declined", "expired")`
  - `create(*, id: str, chat_session_id: str, user_id: str, turn_id: str | None, initiator: str, tool_name: str | None, hold_kind: str, method: str, path: str, route_template: str, content_type: str, request_digest: str, request_encrypted: bytes, preview: dict, expires_at: datetime) -> tuple[dict, bool]` — runs `INSERT … ON CONFLICT (chat_session_id, request_digest) WHERE state = 'pending' DO NOTHING`; on a conflict it returns the existing pending row and `False`.
  - Reads:
    - `get(request_id: str) -> dict | None` (all columns)
    - `list_for_session(chat_session_id: str, user_id: str, *, limit: int = 50) -> list[dict]` (no encrypted columns, newest first)
  - Counts and checks:
    - `count_pending(*, chat_session_id: str | None = None, user_id: str | None = None) -> int`
    - `count_created_since(chat_session_id: str, since: datetime) -> int`
    - `declined_digest_since(chat_session_id: str, request_digest: str, since: datetime) -> bool`
    - `declines_since(chat_session_id: str, since: datetime) -> int`
    - `executed_identical_since(chat_session_id: str, request_digest: str, since: datetime) -> datetime | None`
  - Transitions:
    - `approve(request_id: str, *, by_user_id: str, execution_jti: str, now: datetime) -> dict | None` — pending → approved, only while `expires_at > now`
    - `decline(request_id: str, *, by_user_id: str, now: datetime) -> dict | None`
    - `expire(request_id: str, *, reason: str, now: datetime) -> dict | None` — pending → expired
    - `claim_execution(request_id: str, *, execution_jti: str, now: datetime) -> dict | None` — approved, with an equal jti and `execution_started_at IS NULL` → sets `execution_started_at`; returns the row with `request_encrypted`
    - `finish(request_id: str, *, state: Literal["executed", "failed"], reason: str | None, result_status: int | None, result_content_type: str | None, result_encrypted: bytes | None, result_truncated: bool, now: datetime) -> dict | None` — approved → `state`; nulls `request_encrypted`; sets `executed_at` and `finished_at`
    - `mark_result_read(request_id: str, now: datetime) -> bool` — sets `result_read_at` only while it is null
  - Sweep:
    - `reap_stale_approved(*, older_than: datetime, now: datetime) -> list[dict]` — approved rows with `executed_at IS NULL` and `decided_at < older_than` → failed with `outcome_unknown`
    - `expire_due(now: datetime) -> list[dict]` — pending rows with `expires_at <= now` → expired with `timeout`
    - `purge(*, before: datetime) -> int` — terminal rows with `finished_at < before` get `request_encrypted` and `result_encrypted` nulled
- Every transition is one `UPDATE … WHERE id = :id AND state = :from … RETURNING`, as in `agent_settings_changes_pg.transition`. Terminal transitions set `finished_at = now` and null `request_encrypted`.
- The table `chat_admin_change_requests`:
  - has the spec §5.3 columns, plus `finished_at timestamptz null`, `result_read_at timestamptz null` and `result_truncated boolean not null default false`;
  - has a check constraint on `state` over `STATES`;
  - has a partial unique index on `(chat_session_id, request_digest) WHERE state = 'pending'`;
  - has indexes on `(chat_session_id, user_id)`, `(user_id, state)` and `(state, expires_at)`;
  - has a unique `execution_jti`.

- [ ] **Step 1: Write the repository tests.** Use `pytestmark = pytest.mark.pg_only` and the `pg_engine_at_head` fixture, or the pattern of the file's nearest sibling.

```python
def test_an_identical_pending_request_returns_the_existing_row(repo):
    first, created = repo.create(**_req(id="a"))
    again, created_again = repo.create(**_req(id="b"))
    assert (created, created_again, again["id"]) == (True, False, "a")

def test_run_starts_once_under_concurrency(repo):
    repo.create(**_req(id="a"))
    approvals = _in_threads(8, lambda i: repo.approve("a", by_user_id="u1", execution_jti=f"j{i}", now=NOW))
    winners = [row for row in approvals if row]
    assert len(winners) == 1
    jti = winners[0]["execution_jti"]
    claims = _in_threads(8, lambda i: repo.claim_execution("a", execution_jti=jti, now=NOW))
    assert sum(1 for row in claims if row) == 1

def test_an_expired_request_cannot_be_approved(repo):
    repo.create(**_req(id="a", expires_at=NOW - timedelta(seconds=1)))
    assert repo.approve("a", by_user_id="u1", execution_jti="j", now=NOW) is None

def test_finishing_drops_the_request_bytes_and_purge_drops_the_result(repo):
    repo.create(**_req(id="a"))
    repo.approve("a", by_user_id="u1", execution_jti="j", now=NOW)
    repo.claim_execution("a", execution_jti="j", now=NOW)
    done = repo.finish("a", state="executed", reason=None, result_status=201, result_content_type="application/json", result_encrypted=b"x", result_truncated=False, now=NOW)
    assert done["request_encrypted"] is None and done["state"] == "executed"
    assert repo.purge(before=NOW + timedelta(hours=2)) == 1
    assert repo.get("a")["result_encrypted"] is None
```

`_in_threads(n, fn)` runs `fn(i)` on `n` threads behind a `threading.Barrier`. The concurrency test is exception 3; the others are basic coverage.

- [ ] **Step 2: Run the tests and expect failure** (`chat_admin_change_requests_repo` is missing).

```bash
eval "$T tests/db_pg/test_chat_admin_change_requests_pg.py"
```

- [ ] **Step 3: Write the model and the repository.** Add the SQLAlchemy model to `src/db_pg.py` (`Base.metadata`) and write the repository. Add a `_REGISTRY` entry with only the `PG` backend, plus `def chat_admin_change_requests_repo() -> Any: return _build("chat_admin_change_requests")`; see `references/repo-parity.md`.

- [ ] **Step 4: Write the Alembic revision last.** Use `revision = "0587_chat_admin_change_requests"` and `down_revision = "0586_session_analysis_snapshots"`; `upgrade` creates the table and indexes, and `downgrade` drops them. Then run:

```bash
$PY scripts/dev/renumber_migration.py --base origin/zs/teag-2262-admin-rights-in-chat
cat migrations/HEAD   # expect 0587_chat_admin_change_requests
```

- [ ] **Step 5: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/db_pg/test_chat_admin_change_requests_pg.py tests/db_pg/test_alembic_roundtrip.py tests/test_alembic_revision_ratchet.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_db_schema_version_frozen.py"
.venv/bin/ruff check src/repositories/chat_admin_change_requests_pg.py src/db_pg.py src/repositories/__init__.py migrations/versions/0587_chat_admin_change_requests.py tests/db_pg/test_chat_admin_change_requests_pg.py
```

- [ ] **Step 6: Commit.**

```bash
git add src/repositories/chat_admin_change_requests_pg.py src/repositories/__init__.py src/db_pg.py migrations/versions/0587_chat_admin_change_requests.py migrations/shipped/0587_chat_admin_change_requests migrations/HEAD tests/db_pg/test_chat_admin_change_requests_pg.py
git commit -m "feat(chat): TEAG-2262 store admin change requests in Postgres" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Withheld-admin box and eligibility predicates

Size S. Per-task review: yes (authorization primitives).

**Files:**
- Modify: `app/auth/admin_gate.py`; `app/auth/access.py` (`is_user_admin` at `:230`, the god-mode branch of `can_access` at `:419-424`, the closure refusal of `require_admin` at `:728`)

**Interfaces:**
- Produces, in `app/auth/admin_gate.py`:
  - `CHAT_ADMIN_WRITES_SWITCH = "chat_admin_writes"`, `ADMIN_CHANGE_REQUEST_CLAIM = "admin_change_request"` and `CHAT_NEVER_EVEN_WITH_APPROVAL = "This cannot be done from a chat, even with your approval."`
  - `open_withheld_box() -> Token`, `reset_withheld_box(token: Token) -> None`, `note_withheld(kind: str) -> None` (a no-op without a box) and `withheld_kinds() -> tuple[str, ...]`. The box is a mutable `list` in a `ContextVar`, the same shape as `open_capped_for_request` / `cap_subject` in this file.
  - `chat_admin_writes_on() -> bool` — `switch_value` is true for `chat_admin_writes`, `chat_admin_reads` and `chat_broker_admin_reads`, and `use_pg()` holds.
  - `chat_admin_writes_session_eligible(session_id: str, user_id: str) -> bool` — `chat_admin_writes_on()`, a memoized `is_own_web_chat`, the session is not `archived`, and `person_is_admin(user_id)`.
  - `chat_admin_change_eligibility(payload: Optional[dict], method: str) -> Optional[str]`:
    - Returns `None` unless all of these hold: the method is not in `{GET, HEAD, OPTIONS}`; `admin_gate_closed is True`; `scope == "chat"`; `typ in (None, "session")`; `chat_session_id` and `sub` are present; and `chat_admin_writes_session_eligible` is true.
    - Otherwise returns `"same_origin_apps"` when `switch_value("data_apps_allow_same_origin")` is on.
    - Otherwise returns `"no_vault_key"` when `secrets_vault.can_store_secrets()` is false.
    - Otherwise returns `"eligible"`.
- Three notes, each taken only when the closure flipped the answer:
  - `is_user_admin` calls `note_withheld("is_user_admin")` when `is_admin_closed_subject(user_id)` is what returns `False`.
  - The god-mode branch of `can_access` calls `note_withheld(f"god_mode:{resource_type}")` when the user is in the Admin group and `is_admin_closed_subject(user_id)` paused god-mode.
  - `require_admin` calls `note_withheld("require_admin")` when it refuses on `user["admin_gate_closed"]`.

- [ ] **Step 1: Implement** the constants, the box, the predicates and the three notes. No new test (rule 13): the observable behaviour is the hold, which Task 5's `test_an_admin_without_build_apps_is_held_and_a_holder_is_not` covers.
- [ ] **Step 2: Run the existing gate tests and lint; expect all to pass.**

```bash
eval "$T tests/test_native_foundation_mcp.py tests/test_session_only_credentials.py tests/test_super_admin_transcript_gates.py tests/test_api_me.py"
.venv/bin/ruff check app/auth/admin_gate.py app/auth/access.py
```

- [ ] **Step 3: Commit.**

```bash
git add app/auth/admin_gate.py app/auth/access.py
git commit -m "feat(auth): TEAG-2262 note when the chat closure withheld an admin answer; eligibility for held admin writes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Hold service, preview, outside content, masking, attribution

Size L. Per-task review: yes (limits, digest, replay verification).

**Files:**
- Create: `app/chat/admin_change_requests.py`, `app/chat/admin_change_preview.py`, `app/chat/outside_content.py`, `tests/db_pg/test_chat_admin_change_service_pg.py`, `tests/test_chat_outside_content.py`
- Modify: `src/secret_masking.py`, `src/audit_context.py:81-231`, `app/notifications.py` (`NEEDS_YOU_KINDS`), `tests/test_secret_masking.py`

**Interfaces:**
- Consumes:
  - from earlier tasks: the Task 2 repository, the Task 1 audit actions and the Task 3 constants;
  - existing helpers: `src.workflows.actions.common.digest_of`, `app.secrets_vault.encrypt_secret` / `decrypt_secret`, `app.chat.turn_context.read_turn`, `app.chat.inbound.publish_control`, `app.notifications.publish_notification` and `app.coordination.factory.coordination`.
- Produces, in `app/chat/admin_change_requests.py`:
  - Constants: `HEADER = "X-Agnes-Admin-Change"`, `TOOL_HEADER = "X-Agnes-Tool"`, `MAX_PENDING_PER_SESSION = 3`, `MAX_PENDING_PER_PERSON = 10`, `MAX_HOLDS_PER_SESSION_PER_HOUR = 20`, `DECLINE_COOLDOWN = timedelta(minutes=10)`, `DECLINES_BEFORE_PAUSE = 3`, `DECLINE_PAUSE = timedelta(minutes=30)`, `IDENTICAL_RAN_WINDOW = timedelta(minutes=10)`, `MAX_BODY_BYTES = 65536`, `RESULT_CAP_BYTES = 1048576`, `STALE_APPROVED = timedelta(minutes=5)`, `RESULT_RETENTION = timedelta(hours=1)`, `WAIT_MAX_S = 25`.
  - `@dataclass(frozen=True) class HeldRequest: method: str; path: str; raw_query: str; content_type: str; body: bytes`
  - `class HoldRefused(Exception)`, with `status: int`, `code: str` and `message: str`.
  - `request_digest(held: HeldRequest) -> str` = `digest_of({"method", "path", "raw_query", "content_type", "body_sha256"})`.
  - `holdable(held: HeldRequest) -> bool` — the body is at most `MAX_BODY_BYTES`, and either empty or (`content_type` is `application/json` and the body parses as JSON).
  - `hold(*, session_id: str, user_id: str, initiator: Literal["command", "tool"], tool_name: str | None, hold_kind: str, route_template: str, held: HeldRequest) -> dict` — synchronous:
    1. Check the limits in this order: dedupe, recently declined, declined repeatedly, then the per-session, per-person and hourly caps.
    2. Create the record with `id = uuid4().hex`, `expires_at = now + chat_config().approval_timeout_seconds`, and `turn_id` from an open `read_turn`.
    3. Write `chat.admin_change.request` (`client_kind="broker"`, params per spec §5.8).
    4. Call `publish_change(row)`.
    5. For a new row, also call `publish_notification(user_id, {"kind": "admin_change_request", "title": "Your chat asks to make an admin change", "event_key": f"admin_change:{id}", "url": f"/chat?session={session_id}"})`.
    - A dedupe hit returns the existing row and publishes nothing.
    - A refusal writes `chat.admin_change.refuse` with the reason, then raises `HoldRefused`.
  - `refuse(*, session_id: str, user_id: str, route_template: str, reason: str) -> None` — writes the audit row only. The middleware uses it for `never:*`, `same_origin_apps`, `no_vault_key` and `body_not_holdable`.
  - `pending_body(row: dict) -> dict` — the spec §5.5 JSON, with its keys and message verbatim.
  - `effective_state(row: dict, now: datetime) -> str` — a pending row past `expires_at` reads as `expired`; an approved row without `executed_at` whose `decided_at` is older than `STALE_APPROVED` reads as `failed`.
  - `public_view(row: dict, now: datetime) -> dict` — `request_id`, `state`, `state_reason`, `expires_at`, `digest`, `preview`, `turn_id`, `created_at` and `result_status`.
  - `change_channel(request_id: str) -> str` = `f"admin-change:{request_id}"`.
  - `publish_change(row: dict) -> None` — synchronous. It calls `coordination().publish(change_channel(id), state)` and `publish_control(session_id, "admin_change", extra={"request_id": id})`, running the latter with `asyncio.run` as `app/chat/agent_run_cancel.py:230` does. It swallows `CoordinationUnavailable` with a warning. Call it from a worker thread only; from async code use `await asyncio.to_thread(publish_change, row)`.
  - `verify_replay(*, request_id: str, jti: str, held: HeldRequest, now: datetime) -> bool` — true only when the row is `approved`, `execution_jti == jti`, the method, path and `request_digest(held)` equal the record, and `claim_execution` succeeds.
  - `async wait_for_change(request_id: str, deadline: float) -> None` — subscribes to `change_channel` and re-reads every 1 s. It returns when the effective state is neither pending nor approved, or at the deadline (the `app/chat/agent_jobs.py:360` pattern).
  - Refusal codes and copy:

    | Code | Status | Message |
    |---|---|---|
    | `admin_change_rate_limited` | 429 | "Too many admin changes are waiting in this chat. Wait for the person to answer the open cards." |
    | `admin_change_recently_declined` | 403 | "The person declined this exact change a few minutes ago. Do not ask again unless they ask you to." |
    | `admin_change_declined_repeatedly` | 403 | "The person declined several admin changes in this chat. New ones are paused for 30 minutes." |
    | `admin_change_body_not_holdable` | 403 | "This admin change cannot be held for approval from a chat. Ask the person to make it in the web app." |
    | `admin_change_unavailable` (for `same_origin_apps` and `no_vault_key`) | 403 | "Admin changes from this chat are not available on this instance. Ask the person to make it in the web app." |

- Produces, in `app/chat/admin_change_preview.py`:
  - `build_preview(*, held: HeldRequest, route_template: str, hold_kind: str, initiator: str, tool_name: str | None, digest: str, expires_at: datetime, outside_content: bool, identical_ran_at: datetime | None) -> dict`, with these keys:
    - `summary`, `authority`, `asked_by`, `method`, `path`, `route`, `digest`, `expires_at`;
    - `query`: a list of `[name, value]`, with credential names masked;
    - `body`: masked, pretty JSON text, at most 16 KiB, or `None`; plus `body_truncated`, `body_fields` and `hidden_fields`;
    - `outside_content` and `identical_ran_at`.
  - `DESCRIBERS: dict[str, Callable[[Any], str | None]]`, with two v1 entries:
    - `"POST /api/data-apps"` → `Create the data app "{name}" ({slug}).`
    - `"POST /api/admin/register-table"` → `Register the table {id}.`
  - Without a describer, the summary is `Make an admin change: {METHOD} {route_template}`.
  - `authority`:
    - for `admin_route`: "This needs your admin rights."
    - for `admin_authority:god_mode:<type>`: "This needs your admin rights ({display_name} comes from your admin role).", using the resource type's `display_name`.
    - Both are followed by " Nothing changes until you run it."
  - `asked_by`: "the chat's {tool_name} tool" or "a command in the chat".
- Produces, in `app/chat/outside_content.py`:
  - `reads_outside_content(tool: str) -> bool`, true for:
    - `WebFetch`, `WebSearch`, `mcp__agnes__web_fetch`, `mcp__agnes-foundation__web_fetch` and `mcp__agnes-foundation__web_search`;
    - any `mcp__agnes__<source>.<tool>` passthrough;
    - any `mcp__<server>__…` whose server is not `agnes` or `agnes-foundation`.
  - `mark_turn(session_id: str, turn_id: str) -> None` — `kv_set(f"chat:turn-outside:{session_id}:{turn_id}", "1", ttl_s=TURN_TTL_SECONDS)`.
  - `turn_read_outside(session_id: str, turn_id: str | None) -> bool`.
  - Neither `mark_turn` nor `turn_read_outside` ever raises.
- Produces, in `src/secret_masking.py`: `mask_credential_fields(value: Any) -> tuple[Any, int]` — a recursive copy in which a dict value whose key matches `_is_credential_name` becomes `"(hidden)"`; it also returns the hidden count.
- Produces, in `src/audit_context.py`:
  - `broker_replay_session() -> str | None`;
  - `admin_change_replay(request_id: str)`, a context manager on a second `ContextVar`;
  - `apply_broker_replay_attribution` also sets `params.admin_change_request_id` when that variable is set.

- [ ] **Step 1: Write the tests.**

```python
# tests/test_secret_masking.py
def test_mask_credential_fields_hides_credential_keys_and_counts_them():
    masked, hidden = mask_credential_fields({"name": "x", "api_key": "s", "nested": [{"password": "p", "keep": 1}]})
    assert masked == {"name": "x", "api_key": "(hidden)", "nested": [{"password": "(hidden)", "keep": 1}]}
    assert hidden == 2

# tests/test_chat_outside_content.py
@pytest.mark.parametrize("tool,expected", [("WebFetch", True), ("WebSearch", True), ("mcp__agnes__crm.search", True), ("mcp__gmail__read", True), ("mcp__agnes__query", False), ("Bash", False)])
def test_outside_content_tools(tool, expected):
    assert reads_outside_content(tool) is expected

# tests/db_pg/test_chat_admin_change_service_pg.py  (pg_only, basic coverage of the limits)
def test_a_fourth_pending_request_in_a_conversation_is_refused(service_world):
    for n in range(3):
        hold(**service_world.hold_args(body=f'{{"n": {n}}}'.encode()))
    with pytest.raises(HoldRefused) as refused:
        hold(**service_world.hold_args(body=b'{"n": 3}'))
    assert refused.value.code == "admin_change_rate_limited"

def test_a_recently_declined_request_is_refused_without_a_card(service_world):
    row = hold(**service_world.hold_args())
    chat_admin_change_requests_repo().decline(row["id"], by_user_id="admin1", now=datetime.now(UTC))
    with pytest.raises(HoldRefused) as refused:
        hold(**service_world.hold_args())
    assert refused.value.code == "admin_change_recently_declined"
```

`service_world` seeds a session in `chat_session_repo()` owned by `admin1`. Its `hold_args(**overrides)` returns the arguments for holding `POST /api/admin/memory-domains`.

- [ ] **Step 2: Run the tests and expect failure** (the imports are missing).

```bash
eval "$T tests/test_secret_masking.py tests/test_chat_outside_content.py tests/db_pg/test_chat_admin_change_service_pg.py"
```

- [ ] **Step 3: Implement** the five modules and the `NEEDS_YOU_KINDS` entry to the interfaces above.
  - Encrypt `{"raw_query": …, "body_b64": …}` as JSON with `encrypt_secret`.
  - Build the preview before the insert, so a dedupe hit keeps the first preview.
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_secret_masking.py tests/test_chat_outside_content.py tests/db_pg/test_chat_admin_change_service_pg.py tests/test_audit_context_autofill.py tests/test_broker_routes.py"
.venv/bin/ruff check app/chat/admin_change_requests.py app/chat/admin_change_preview.py app/chat/outside_content.py src/secret_masking.py src/audit_context.py app/notifications.py
```

- [ ] **Step 5: Commit.**

```bash
git add app/chat/admin_change_requests.py app/chat/admin_change_preview.py app/chat/outside_content.py src/secret_masking.py src/audit_context.py app/notifications.py tests/test_secret_masking.py tests/test_chat_outside_content.py tests/db_pg/test_chat_admin_change_service_pg.py
git commit -m "feat(chat): TEAG-2262 hold service for admin change requests: limits, preview, digest, replay check" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: The middleware, the broker, the resolver

Size L. Per-task review: yes (the choke point).

**Files:**
- Create: `app/middleware/chat_admin_change.py`, `tests/db_pg/_chat_admin_change_world.py`, `tests/db_pg/test_chat_admin_change_hold_pg.py`
- Modify:
  - `app/main.py:3771-3777` (register the middleware between `ViewAsReadOnlyMiddleware` and `AdminGateClosedMiddleware`)
  - `app/api/broker.py:864-920` and `:511-512`
  - `app/auth/pat_resolver.py:837-845`
  - `app/auth/critical_actions.py:94-111`

**Interfaces:**
- Consumes:
  - from Task 1: `classify` and `posture_for`;
  - from Task 3: `chat_admin_change_eligibility`, `chat_admin_writes_session_eligible`, `open_withheld_box`, `withheld_kinds`, `ADMIN_CHANGE_REQUEST_CLAIM`, `CHAT_WITHOUT_ADMIN_RIGHTS` and `CHAT_NEVER_EVEN_WITH_APPROVAL`;
  - from Task 4: the whole hold service and `audit_context.broker_replay_session`.
- Produces:
  - `ChatAdminChangeMiddleware(app)`.
  - On a verified replay, `scope["state"]["admin_change_request_id"]`, which handlers read as `request.state.admin_change_request_id`.
- Produces, in `tests/db_pg/_chat_admin_change_world.py`:
  - The fixture `admin_change_world(seeded_app_both, monkeypatch)`. It turns the switches `chat_admin_writes`, `chat_admin_reads` and `chat_broker_admin_reads` on, sets a vault key, and creates a web session owned by `admin1`. It returns an object with:
    - `client` and `session_id`;
    - `chat_headers(session_id=None)` (`_mint_identity_jwt`), `ticket_headers(scope="main")` (`ticket_repo().mint`) and `foundation_headers()` (`sandbox_foundation._mint_mcp_access_token(..., native_sandbox=True)`);
    - `browser_headers(user="admin1")`: a plain session JWT plus `Origin: <public base url>`.
  - The fixture `switches_off(admin_change_world, monkeypatch)`.
  - Constants: `HOLD_PATH = "/api/admin/memory-domains"` and `HOLD_BODY = {"name": "Churn", "slug": "churn"}`.
  - Helpers that Tasks 7 and 10 reuse:
    - `held_request(world, *, path=HOLD_PATH, body=HOLD_BODY, method="POST") -> tuple[str, str]` — holds through `chat_headers` and returns `(request_id, request_digest)`, reading the digest from the repository;
    - `decide_as(world, request_id, decision, digest, headers=None) -> httpx.Response`;
    - `age_request(request_id, seconds) -> None` — moves `created_at` and `expires_at` back with SQL.

The middleware algorithm is pure ASGI. Nothing in it buffers unless the request is eligible.

```text
http only; payload = verify_token(bearer) when the bearer looks like a JWT
if payload carries ADMIN_CHANGE_REQUEST_CLAIM:
    buffer body (cap MAX_BODY_BYTES + 1); held = HeldRequest(method, scope["path"], raw query, content-type, body)
    ok = run_in_threadpool(verify_replay, request_id=claim, jti=payload["jti"], held=held, now=now)
    if not ok: 401 {"detail": "admin_change_replay_refused"}
    scope["state"]["admin_change_request_id"] = claim; call app with a receive that replays the buffered body
if method in GET/HEAD/OPTIONS or payload lacks the closure or scope != "chat": pass
rc = classify(scope["app"], method, scope["path"]); if rc.posture == "pass": pass
verdict = run_in_threadpool(chat_admin_change_eligibility, payload, method); if verdict is None: pass
never -> refuse(reason="never:<reason>") -> 403 {"detail": {"code": "admin_change_never", "message": f"{CHAT_WITHOUT_ADMIN_RIGHTS} {CHAT_NEVER_EVEN_WITH_APPROVAL}"}}
hold_on_admin_refusal and verdict != "eligible": pass (a holder of the grant still gets the route's own answer)
hold and verdict != "eligible": refuse(reason=verdict) -> 403 admin_change_unavailable
initiator = "command" if broker_replay_session() else "tool"; tool_name = header X-Agnes-Tool only when initiator == "tool"
hold -> buffer; not holdable -> refuse body_not_holdable -> 403; else hold(...) -> 202 pending_body + HEADER; HoldRefused -> its status/code/message
hold_on_admin_refusal -> buffer (not holdable -> pass the buffered request through unchanged)
    token = open_withheld_box(); call app with replaying receive and a send that holds back http.response.start
    if start.status == 403 and withheld_kinds(): drain and drop the inner response; hold(hold_kind=f"admin_authority:{kinds[0]}") -> 202
    else: forward the held start and every body message unchanged; reset_withheld_box(token) in finally
```

- [ ] **Step 1: Write the tests** in `tests/db_pg/test_chat_admin_change_hold_pg.py` (`pg_only`). They cover the hold half of test 1, test 2, the hold half of test 3, the replay half of test 6, and test 7.

```python
def test_a_cli_admin_write_is_held_and_nothing_runs(admin_change_world):  # basic coverage, test 1
    w = admin_change_world
    held = w.client.post("/api/broker/agnes-api", headers=w.ticket_headers(), json={"method": "POST", "path": HOLD_PATH, "body": HOLD_BODY})
    assert held.status_code == 202 and held.json()["status"] == "admin_change_pending"
    assert held.headers["x-agnes-admin-change"] == held.json()["request_id"]
    row = chat_admin_change_requests_repo().get(held.json()["request_id"])
    assert (row["state"], row["initiator"], row["hold_kind"]) == ("pending", "command", "admin_route")
    assert not _memory_domain_exists("churn")

def test_a_foundation_tool_write_converges_on_the_same_hold(admin_change_world):  # basic coverage, test 2
    held = admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.foundation_headers(), json=HOLD_BODY)
    assert held.status_code == 202
    assert chat_admin_change_requests_repo().get(held.json()["request_id"])["initiator"] == "tool"

def test_an_admin_without_build_apps_is_held_and_a_holder_is_not(admin_change_world):  # basic coverage, test 3
    held = admin_change_world.client.post("/api/data-apps", headers=admin_change_world.chat_headers(), json=_app_body("churn-explorer"))
    assert held.status_code == 202
    assert chat_admin_change_requests_repo().get(held.json()["request_id"])["hold_kind"].startswith("admin_authority:")
    _grant_build_apps("admin1")
    created = admin_change_world.client.post("/api/data-apps", headers=admin_change_world.chat_headers(), json=_app_body("churn-two"))
    assert created.status_code == 201

def test_an_identical_request_while_pending_returns_the_same_card(admin_change_world):  # review focus 1
    first = admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.chat_headers(), json=HOLD_BODY)
    again = admin_change_world.client.post(HOLD_PATH, headers=admin_change_world.chat_headers(), json=HOLD_BODY)
    assert again.json()["request_id"] == first.json()["request_id"]

@pytest.mark.parametrize("case", ["switch_off", "non_admin", "co_session", "agent_session", "group_route"])
def test_not_eligible_keeps_todays_refusal_and_holds_nothing(admin_change_world, case):  # exception 2, test 7
    response = _attempt(admin_change_world, case)
    assert response.status_code == 403
    assert chat_admin_change_requests_repo().count_pending(user_id=_user_for(case)) == 0

def test_a_never_route_is_refused_even_with_approval_wording(admin_change_world):  # exception 2
    refused = admin_change_world.client.post("/api/admin/groups", headers=admin_change_world.chat_headers(), json={"name": "x"})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "admin_change_never"

def test_the_replay_credential_runs_once_and_only_its_own_bytes(admin_change_world):  # exception 2, test 6
    rid, jti = _approved(admin_change_world)
    token = _replay_token(rid, jti)
    assert admin_change_world.client.post(HOLD_PATH, headers=_bearer(token), json={**HOLD_BODY, "slug": "other"}).status_code == 401
    assert admin_change_world.client.post(HOLD_PATH, headers=_bearer(token), json=HOLD_BODY).status_code == 201
    assert admin_change_world.client.post(HOLD_PATH, headers=_bearer(token), json=HOLD_BODY).status_code == 401
    assert admin_change_world.client.get("/api/me", headers=_bearer(token)).status_code == 401
```

- `_approved` calls `held_request` and then `repo.approve`.
- `_replay_token` mints with `create_access_token(..., expires_delta=timedelta(seconds=60), token_id=jti, extra_claims={"scope": "chat", "chat_session_id": sid, ADMIN_CHANGE_REQUEST_CLAIM: rid})`.
- The changed-body attempt runs first, because a mismatched digest refuses before `claim_execution`.

- [ ] **Step 2: Run the tests and expect failure.** Without the middleware, the route answers 403 `admin_mutations_require_interactive_auth` or `Admin access required`.

```bash
eval "$T tests/db_pg/test_chat_admin_change_hold_pg.py"
```

- [ ] **Step 3: Write the middleware** per the algorithm. Register it in `app/main.py` between the two existing lines, so it ends up inside `AdminGateClosedMiddleware` and outside `ViewAsReadOnlyMiddleware`.
- [ ] **Step 4: Change the broker.**
  - In `_replay`, compute `admin_write = is_admin_route and method not in _ADMIN_READ_METHODS`.
  - When `admin_write and row.get("scope") == "main"` and `await asyncio.to_thread(chat_admin_writes_session_eligible, session_id, actor_user_id)` holds, replay instead of refusing.
  - Mint with `admin_gate_closed=not (is_admin_route and method in _ADMIN_READ_METHODS)`.
  - Log `broker_admin_read_replayed` only for reads.
  - Add `"x-agnes-admin-change"` to `_FORWARDED_RESPONSE_HEADERS`.
  - The `mcp` and `data_apps` scopes and `interactive_session_required` stay as they are.
- [ ] **Step 5: Change the resolver.** In `resolve_token_to_user`, before the user lookup, a payload carrying `ADMIN_CHANGE_REQUEST_CLAIM` returns `(None, "invalid_token")`, unless `request is not None` and `getattr(request.state, "admin_change_request_id", None) == payload[ADMIN_CHANGE_REQUEST_CLAIM]`.
- [ ] **Step 6: Change critical actions.** `require_person_ok` returns early when `getattr(request.state, "admin_change_request_id", None)` is set, because the server-held approval is that request's OK.
- [ ] **Step 7: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/db_pg/test_chat_admin_change_hold_pg.py tests/test_broker_routes.py tests/db_pg/test_agent_exchange_guard_pg.py tests/db_pg/test_agent_settings_changes_pg.py tests/test_native_foundation_mcp.py tests/test_route_auth_guard.py"
.venv/bin/ruff check app/middleware/chat_admin_change.py app/main.py app/api/broker.py app/auth/pat_resolver.py app/auth/critical_actions.py tests/db_pg/_chat_admin_change_world.py tests/db_pg/test_chat_admin_change_hold_pg.py
```

- [ ] **Step 8: Commit.**

```bash
git add app/middleware/chat_admin_change.py app/main.py app/api/broker.py app/auth/pat_resolver.py app/auth/critical_actions.py tests/db_pg/_chat_admin_change_world.py tests/db_pg/test_chat_admin_change_hold_pg.py
git commit -m "feat(chat): TEAG-2262 hold eligible admin writes from a chat in one middleware; verify the approved replay" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Decide, execute, sweep

Size L. Per-task review: yes (execution authority).

**Files:**
- Create: `app/chat/admin_change_execute.py`
- Modify: `app/worker/kinds_jobs_prune.py` (call `sweep` at the end of `run_jobs_prune` and put its result under the key `admin_changes`)

**Interfaces:**
- Consumes:
  - from Task 2: the repository;
  - from Task 3: `chat_admin_writes_on`, `chat_admin_writes_session_eligible` and `ADMIN_CHANGE_REQUEST_CLAIM`;
  - from Task 4: `effective_state`, `request_digest`, `HeldRequest`, `publish_change` and the constants, plus `audit_context.broker_replay` and `admin_change_replay`.
  - Do not reuse `app.api.broker._BrokerReplayApp`; set the replay context explicitly.
- Produces:
  - `class DecisionRefused(Exception)`, with `status: int`, `code: str` and `message: str`. The codes are `admin_change_not_found` (404), `admin_change_expired` (410), `admin_change_already_decided` (409), `admin_change_digest_mismatch` (409), `admin_change_feature_off` (409) and `admin_change_not_eligible` (409).
  - `decide(*, request_id: str, user_id: str, decision: Literal["run", "decline"], digest: str, now: datetime) -> dict` — synchronous; the routes call it from a worker thread. The first check that applies decides:
    1. The record is missing or belongs to another person → 404.
    2. The effective state is `expired` → `expire(reason="timeout")`, publish, 410.
    3. The record is not pending → 409 `admin_change_already_decided`.
    4. The digest differs → 409 `admin_change_digest_mismatch`.
    5. `decline` → `decline`, audit `chat.admin_change.decline` (`client_kind="web"`), publish, and return `{"state": "declined"}`.
    6. `run` with `chat_admin_writes_on()` false → expire with `feature_off`, then 409 `admin_change_feature_off`.
    7. `run` with same-origin apps on → expire with `same_origin_apps`, then 409.
    8. `run` with `chat_admin_writes_session_eligible` false → expire with `session_closed` (the session is missing or archived) or `no_longer_admin`, then 409 `admin_change_not_eligible`.
    9. `run` → `approve(execution_jti=uuid4().hex)`. A `None` result → 409 `admin_change_already_decided`. Otherwise audit `chat.admin_change.approve` (`client_kind="web"`), publish, and return `{"state": "approved", "execution_jti": jti}`.
  - `async execute(app, request_id: str, execution_jti: str) -> None` — the spec §5.5 steps:
    1. Decrypt the request and recompute the digest. On a mismatch, `finish(state="failed", reason="integrity")` and send nothing.
    2. Mint `create_access_token(user_id, email, expires_delta=timedelta(seconds=60), token_id=execution_jti, extra_claims={"scope": "chat", "chat_session_id": sid, ADMIN_CHANGE_REQUEST_CLAIM: request_id})`.
    3. Inside `broker_replay(sid)` and `admin_change_replay(request_id)`, send the request with `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://admin-change-replay")` to `path` + `?raw_query`, under `asyncio.wait_for(..., 120)`. Send only `Authorization`, `Content-Type` (when not empty) and the stored body.
    4. Store the status, the content type and the body, capped at `RESULT_CAP_BYTES` (setting `result_truncated`) and encrypted. Call `finish(state="executed")` for any HTTP status, or `failed` with `outcome_unknown` on a timeout or an exception.
    5. Audit `chat.admin_change.run` (`client_kind="broker"`; result `success` for a status below 400, otherwise `failure`; params `status`, `request_id`, `session_id`), then `await asyncio.to_thread(publish_change, row)`.
  - `sweep(now: datetime | None = None) -> dict` — a no-op without `use_pg()`. Otherwise it runs, in order:
    1. `expire_due`, auditing `chat.admin_change.expire` and publishing for each row;
    2. `reap_stale_approved(older_than=now - STALE_APPROVED)`, publishing for each row;
    3. `purge(before=now - RESULT_RETENTION)`.
    It returns the counts.

- [ ] **Step 1: Decide where the tests live.** This task adds no test file of its own. Task 7's route tests cover `decide` and `execute` end to end: tests 1, 4 and 5, the run half of test 3, the digest half of test 6, and review focus 2–5. `sweep` runs against a seeded expired row in Task 7's `test_the_sweep_expires_and_purges`.
- [ ] **Step 2: Implement** the module and the `jobs-prune` hook.
- [ ] **Step 3: Lint, check the imports, and rerun Task 5's tests.**

```bash
.venv/bin/ruff check app/chat/admin_change_execute.py app/worker/kinds_jobs_prune.py
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -c "import app.chat.admin_change_execute, app.worker.kinds_jobs_prune"
eval "$T tests/db_pg/test_chat_admin_change_hold_pg.py"
```

- [ ] **Step 4: Commit.**

```bash
git add app/chat/admin_change_execute.py app/worker/kinds_jobs_prune.py
git commit -m "feat(chat): TEAG-2262 decide and replay a held admin change; expire, reap and purge in jobs-prune" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Routes, audit posture, API reference, OpenAPI

Size M. Per-task review: yes (auth, audit).

**Files:**
- Create: `app/api/chat_admin_changes.py`, `tests/db_pg/test_chat_admin_change_decide_pg.py`
- Modify:
  - `app/main.py` (import and `include_router` next to `chat_session_files_router`, at `:948` and `:4462`)
  - `src/audit_posture.py` (`POSTURE`, `READ_POSTURE`, `READ_SELF_AUDITING`)
  - `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces:**
- Consumes:
  - from Task 6: `decide`, `execute`, `sweep` and `DecisionRefused`;
  - from Task 4: `public_view`, `effective_state`, `wait_for_change`, `HEADER` and `WAIT_MAX_S`;
  - from Task 5: the fixtures and helpers.
- Produces three routes, each with a Pydantic `response_model`:
  - `POST /api/chat/admin-changes/{request_id}/decision`:
    - A plain `def` taking the body `AdminChangeDecisionIn{decision: Literal["run", "decline"], digest: str}`, with `Depends(require_session_token)` and `BackgroundTasks`.
    - The `Origin` header must parse to the scheme and host of `public_base_url(request=request)`; otherwise 403 `admin_change_origin`.
    - Returns `AdminChangeDecisionOut{state: str}`: 202 for `run`, after `background.add_task(execute, request.app, request_id, result["execution_jti"])`, and 200 for `decline`.
    - A `DecisionRefused` becomes its status, with a `{"code", "message"}` detail.
  - `GET /api/chat/admin-changes/{request_id}?wait=0..25`:
    - An `async def` with `Depends(get_current_user)`; it reads the repository through `asyncio.to_thread`.
    - Only the record's `user_id` sees the record, and only with either a browser session (`non_interactive_credential_kind(request) is None`) or a chat credential whose `credential_chat_session_id(request)` equals the record's session. Anyone else gets 404.
    - The answer depends on the record's state:

      | State | Answer |
      |---|---|
      | Pending or approved | `AdminChangeStateOut` (`public_view`), after `wait_for_change` when `wait > 0` |
      | Executed, result stored | `Response(content, status_code=result_status, media_type=result_content_type, headers={HEADER: id})` |
      | Executed, result purged | 200 `{"state": "executed", "result_status": n, "result_available": false}` |
      | Declined | 403 `{"code": "admin_change_declined", "message": "The person declined. Do not ask again unless they ask you to."}` |
      | Expired | 410 `admin_change_expired` |
      | Failed | 502 `admin_change_failed`, with `reason` |

    - The first delivery of a terminal state writes `chat.admin_change.read` when `mark_result_read` returns true.
  - `GET /api/chat/sessions/{chat_id}/admin-changes` — a plain `def` with `Depends(get_current_user)`; returns `AdminChangeListOut{items: list[AdminChangeStateOut]}` from `list_for_session(chat_id, user["id"])`, so a caller only ever sees their own records.
- Produces the audit posture entries:
  - `POSTURE`: `"POST /api/chat/admin-changes/{request_id}/decision": "chat.admin_change.approve"`;
  - `READ_POSTURE`: `"GET /api/chat/admin-changes/{request_id}": "chat.admin_change.read"`, plus a `READ_SELF_AUDITING` entry;
  - `READ_POSTURE`: `"GET /api/chat/sessions/{chat_id}/admin-changes": "exempt:self"`.

- [ ] **Step 1: Write the tests** (`pg_only`; they use `admin_change_world`, `held_request`, `decide_as` and `age_request`).

```python
def test_run_executes_the_held_bytes_and_the_wait_returns_the_real_response(admin_change_world):  # basic coverage, test 1
    w = admin_change_world
    held = w.client.post("/api/broker/agnes-api", headers=w.ticket_headers(), json={"method": "POST", "path": HOLD_PATH, "body": HOLD_BODY}).json()
    digest = chat_admin_change_requests_repo().get(held["request_id"])["request_digest"]
    assert decide_as(w, held["request_id"], "run", digest).status_code == 202
    result = w.client.get(f"/api/chat/admin-changes/{held['request_id']}?wait=5", headers=w.chat_headers())
    assert result.status_code == 201 and result.headers["x-agnes-admin-change"] == held["request_id"]
    row = _audit_rows(action=_memory_domain_create_action())[-1]
    assert row["params"]["broker_session_id"] == w.session_id and row["params"]["admin_change_request_id"] == held["request_id"]

def test_build_apps_through_admin_rights_creates_the_app_after_run(admin_change_world):  # basic coverage, test 3
    rid, digest = held_request(admin_change_world, path="/api/data-apps", body=_app_body("churn-explorer"))
    assert decide_as(admin_change_world, rid, "run", digest).status_code == 202
    assert admin_change_world.client.get(f"/api/chat/admin-changes/{rid}?wait=5", headers=admin_change_world.chat_headers()).status_code == 201

def test_an_expired_request_cannot_be_run(admin_change_world):  # basic coverage, test 4
    rid, digest = held_request(admin_change_world)
    age_request(rid, seconds=301)
    assert decide_as(admin_change_world, rid, "run", digest).status_code == 410
    assert not _memory_domain_exists("churn")

@pytest.mark.parametrize("who,status", [("chat", 403), ("foundation", 403), ("pat", 403), ("other_person", 404)])
def test_only_the_persons_browser_session_decides(admin_change_world, who, status):  # exception 2, test 5
    rid, digest = held_request(admin_change_world)
    assert decide_as(admin_change_world, rid, "run", digest, headers=_headers_for(admin_change_world, who)).status_code == status

def test_a_wrong_digest_runs_nothing(admin_change_world):  # exception 2, test 6
    rid, _ = held_request(admin_change_world)
    answer = decide_as(admin_change_world, rid, "run", "sha256:0")
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "admin_change_digest_mismatch"

def test_a_second_run_click_is_refused_and_nothing_runs_twice(admin_change_world):  # review focus 2
    rid, digest = held_request(admin_change_world)
    first = decide_as(admin_change_world, rid, "run", digest)
    second = decide_as(admin_change_world, rid, "run", digest)
    assert (first.status_code, second.status_code) == (202, 409)

def test_an_empty_delete_holds_and_replays_with_its_query(admin_change_world):  # review focus 3
    rid, digest = held_request(admin_change_world, method="DELETE", path=_hold_delete_path_with_query(), body=None)
    assert decide_as(admin_change_world, rid, "run", digest).status_code == 202
    assert _last_replayed(rid) == ("DELETE", _hold_delete_path_with_query(), b"")

def test_run_after_the_person_lost_admin_is_refused_and_nothing_runs(admin_change_world):  # review focus 4
    rid, digest = held_request(admin_change_world)
    _remove_from_admin_group("admin1")
    assert decide_as(admin_change_world, rid, "run", digest).status_code == 409
    assert chat_admin_change_requests_repo().get(rid)["state_reason"] == "no_longer_admin"

def test_run_after_the_switch_went_off_is_refused(admin_change_world, monkeypatch):  # review focus 5
    rid, digest = held_request(admin_change_world)
    _switch(monkeypatch, "chat_admin_writes", False)
    assert decide_as(admin_change_world, rid, "run", digest).json()["detail"]["code"] == "admin_change_feature_off"

def test_decline_answers_the_chat_with_the_refusal(admin_change_world):
    rid, digest = held_request(admin_change_world)
    assert decide_as(admin_change_world, rid, "decline", digest).status_code == 200
    assert admin_change_world.client.get(f"/api/chat/admin-changes/{rid}", headers=admin_change_world.chat_headers()).json()["detail"]["code"] == "admin_change_declined"

def test_the_sweep_expires_and_purges(admin_change_world):
    rid, _ = held_request(admin_change_world)
    age_request(rid, seconds=301)
    assert sweep()["expired"] >= 1 and chat_admin_change_requests_repo().get(rid)["state"] == "expired"
```

- `_hold_delete_path_with_query()` picks a `hold` DELETE route from `POSTURE` whose handler accepts a query parameter, and seeds what it deletes.
- `_last_replayed(rid)` reads what the replay sent, either through a spy on `ASGITransport` or from the route's own audit row.

- [ ] **Step 2: Run the tests and expect failure** (404 on the routes).

```bash
eval "$T tests/db_pg/test_chat_admin_change_decide_pg.py"
```

- [ ] **Step 3: Implement** the router and register it. Add the posture entries, and add rows for the three routes to `docs/api-reference.md` (auth, body, statuses).
- [ ] **Step 4: Regenerate the OpenAPI snapshot and the SPA types.**

```bash
TESTING=1 AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY scripts/generate_openapi.py > tests/snapshots/openapi.json.tmp && mv tests/snapshots/openapi.json.tmp tests/snapshots/openapi.json
ln -s /Users/zdeneksrotyr/Sources/VsCode/component_factory/tmp_oss/.claude/worktrees/bold-taussig-62854f/web/node_modules web/node_modules && (cd web && node scripts/generate-api.mjs api); rm web/node_modules
```

- [ ] **Step 5: Run the tests and lint; expect all to pass.** The triple-surface test belongs to Task 10 and is not run here.

```bash
eval "$T tests/db_pg/test_chat_admin_change_decide_pg.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py"
.venv/bin/ruff check app/api/chat_admin_changes.py app/main.py src/audit_posture.py tests/db_pg/test_chat_admin_change_decide_pg.py
```

- [ ] **Step 6: Commit.**

```bash
git add app/api/chat_admin_changes.py app/main.py src/audit_posture.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts tests/db_pg/test_chat_admin_change_decide_pg.py
git commit -m "feat(api): TEAG-2262 decide an admin change from the browser; wait for its outcome from the chat" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Frames, delivery, replay on attach, auto-allow, outside-content mark

Size M. Per-task review: yes (who sees a card, auto-allow).

**Files:**
- Modify:
  - `app/chat/frames.py` (two frames, added to the `ServerFrame` union)
  - `app/chat/manager.py`: the control branch near `:12768`, `_replay_pending_approvals_to` at `:5585`, `_allow_without_prompt` at `:11794`, and the `tool_call` hook at `:9180`
  - `tests/snapshots/chat_frames.json`, `web/src/api/chatFrames.d.ts`, `tests/test_chat_manager.py`

**Interfaces:**
- Consumes:
  - from Task 2: the repository, imported inside the methods with `from src.repositories import chat_admin_change_requests_repo` so tests can patch it;
  - from Task 4: `public_view`, `effective_state`, `mark_turn` and `reads_outside_content`;
  - from Task 3: `chat_admin_writes_session_eligible`;
  - from Task 1: `HELD_TOOL_NAMES`.
- Produces:
  - `AdminChangeRequestFrame(_TurnStamped)`: `type: Literal["admin_change_request"]`, `request_id: str`, `digest: str`, `expires_at: str`, `preview: dict[str, JsonValue]`.
  - `AdminChangeResolvedFrame(_TurnStamped)`: `type: Literal["admin_change_resolved"]`, `request_id: str`, `state: Literal["approved", "executed", "failed", "declined", "expired"]`, `result_status: int | None = None`, `state_reason: str | None = None`.
  - `ChatManager._admin_change_frame(row: dict) -> dict` — a pending row gives the request frame; any other row gives the resolved frame.
  - `ChatManager._deliver_admin_change(live, request_id: str) -> None` — loads the row with `asyncio.to_thread` and broadcasts `_admin_change_frame(row)`. The new control branch `elif command == "admin_change":` calls it.
  - `_replay_pending_approvals_to`: when `live.surface == "web"`, also sends every row of `list_for_session(live.chat_id, owner_id)` whose effective state is `pending` or `approved`, loaded with `asyncio.to_thread`. `owner_id` comes from `users_repo().get_by_email(live.user_email)`.
  - `_allow_without_prompt`: before the other grants, it checks for a frame whose tool is `mcp__agnes-foundation__<name>` with `name in HELD_TOOL_NAMES`. When `chat_admin_writes_session_eligible(live.chat_id, owner_id)` holds for that frame, it allows the frame with `grant_key = "server_held_admin_change"`. Approval levels never reach the server card, because the server card never takes this path.
  - The `tool_call` hook: when `reads_outside_content(tool)` holds and the live turn id is set, it calls `mark_turn(live.chat_id, turn_id)` in a thread, once per turn.

- [ ] **Step 1: Write the tests** in `tests/test_chat_manager.py` (basic coverage). They use the file's `manager` fixture, `FakeWS` and `_attach_fake_live_with_fake_handle`, and patch `src.repositories.chat_admin_change_requests_repo` with a small in-memory fake.

```python
def test_new_web_sink_gets_pending_admin_change_cards_replayed(manager, monkeypatch):
    ...  # seed one pending row "r1" in the fake repo; attach; call _replay_pending_approvals_to(live, late)
    assert [f["request_id"] for f in late.sent if f.get("type") == "admin_change_request"] == ["r1"]

def test_an_admin_change_control_broadcasts_its_resolution(manager, monkeypatch):
    ...  # the fake repo returns "r1" declined; await manager._deliver_admin_change(live, "r1")
    assert [f["state"] for f in ws.sent if f.get("type") == "admin_change_resolved"] == ["declined"]

def test_a_held_admin_tool_skips_the_in_sandbox_card_in_an_eligible_chat(manager, monkeypatch):
    ...  # patch chat_admin_writes_session_eligible to True; frame tool "mcp__agnes-foundation__admin_register_table"
    assert await manager._allow_without_prompt(live, frame) is True
    assert _last_audit(manager)["details"]["grant_key"] == "server_held_admin_change"
```

- [ ] **Step 2: Run the tests and expect failure.**

```bash
eval "$T tests/test_chat_manager.py -k admin_change"
```

- [ ] **Step 3: Implement**, then regenerate the frame snapshot and types.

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
git commit -m "feat(chat): TEAG-2262 show admin change cards in the chat and keep them across reconnects" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Web card and loader

Size M. Per-task review: final review only.

Read these first:
- `web/src/patterns/README.md`;
- `.claude/skills/agnes-conventions/references/ui.md` (edits are gated on reading it);
- `web/src/features/chat/ApprovalDecisionView.tsx` (its non-quick branch is the model).

**Files:**
- Create: `web/src/features/chat/AdminChangeCard.tsx`
- Modify: `web/src/features/chat/model.ts` (the decision union), `transcriptReducer.ts` (the `:1079` region), `DecisionView.tsx`, `api.ts`, `useChatSession.ts`, `transcriptReducer.test.ts`

**Interfaces:**
- Consumes:
  - from Task 8: `components['schemas']['AdminChangeRequestFrame' | 'AdminChangeResolvedFrame']`;
  - from Task 7: `AdminChangeStateOut`, `AdminChangeListOut` and `AdminChangeDecisionIn` / `AdminChangeDecisionOut`.
- Produces:
  - In `model.ts`, `interface AdminChangeDecisionCard { kind: 'admin_change'; requestId: string; digest: string; expiresAt: string; preview: AdminChangePreview; state: 'pending' | 'approved' | 'executed' | 'failed' | 'declined' | 'expired'; resultStatus?: number; stateReason?: string; sending: boolean; error?: string }`, added to the decision card union.
  - In the reducer, two cases:
    - `admin_change_request` → `addDecision(state, adminChangeCard(frame), frame, now)`;
    - `admin_change_resolved` → `settleDecision` with the new state.
  - In the `api.ts` object, beside `messages`:
    - `adminChanges: async (chatId: string): Promise<AdminChangeListOut>`;
    - `decideAdminChange: async (requestId: string, decision: 'run' | 'decline', digest: string): Promise<AdminChangeDecisionOut>`.
  - In `useChatSession.ts`, after the first history page loads, call `adminChanges`. Each row is dispatched as the matching frame: pending and approved rows as `admin_change_request`, resolved rows as `admin_change_resolved` with their `turn_id`.
  - `AdminChangeCard({ card, onDecide })`:
    - A pending card shows, in order:
      1. `ChatCardEyebrow` "Your chat asks to make an admin change";
      2. the summary;
      3. the authority line, with "Expires at HH:MM" in local time;
      4. "Asked by: …";
      5. the outside-content warning and the "An identical change ran at HH:MM" warning, when set;
      6. `METHOD path`;
      7. a `DetailsToggle` "Request body (N fields, M hidden)" that opens a `CodeBlock` with wrapping;
      8. a `DetailsToggle` "Technical details" (digest, route);
      9. the buttons **Run it** and **Don't run**.
    - The card uses no `QuickApprovalFrame`, no `useQuickCardFocus` and no keyboard shortcut. The buttons stack under 480 px.
    - An approved card shows "Running…".
    - A resolved card shows the spec's outcome line:
      - "Ran: {status} {reason phrase}" for a status below 400;
      - "Ran: refused ({status} {code})" for a status of 400 or above;
      - "You declined";
      - "Expired, nothing changed";
      - "Outcome unknown" for `failed` with `outcome_unknown`;
      - "Not run: {reason}" for any other `failed` or `expired` reason.
    - A 409 or 410 from `decideAdminChange` shows its `message`, and the card waits for the next frame.
  - `DecisionView.tsx` renders `AdminChangeCard` for `kind === 'admin_change'`. Pending cards sit in `ChatDock` with the other pending decisions.

- [ ] **Step 1: Write the reducer test** in `transcriptReducer.test.ts` (basic coverage, no copy assertions). An `admin_change_request` frame adds a pending `admin_change` decision; an `admin_change_resolved` frame with `state: 'executed'` settles it with `resultStatus`.
- [ ] **Step 2: Run it and expect failure** (`vitest run src/features/chat/transcriptReducer.test.ts`).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the web checks** from Shared commands over the six touched files and the new card; expect them clean.
- [ ] **Step 5: Commit**, after removing the `node_modules` symlink.

```bash
git add web/src/features/chat/AdminChangeCard.tsx web/src/features/chat/model.ts web/src/features/chat/transcriptReducer.ts web/src/features/chat/transcriptReducer.test.ts web/src/features/chat/DecisionView.tsx web/src/features/chat/api.ts web/src/features/chat/useChatSession.ts
git commit -m "feat(web): TEAG-2262 admin change card in the chat: run it or not, then the outcome" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Waiting clients, the wait tool, admin write tool listing

Size M. Per-task review: yes (the tool listing decides who sees what).

**Files:**
- Create: `cli/admin_change_wait.py`, `tests/test_chat_admin_change_clients.py`, `tests/db_pg/test_chat_admin_change_tools_pg.py`
- Modify:
  - `cli/client.py:577-597` (`_request`), and `cli/commands/chat.py` (a new `admin-change` group with `wait`)
  - `app/api/mcp/foundation_tools.py`: `_self_call_client` at `:76`, the new `admin_change_wait` tool, the sentence in each `HELD_TOOL_NAMES` tool's description, and `FOUNDATION_TOOL_NAMES`
  - `app/api/mcp/tools_generator.py` (`_foundation_hidden`, `_visible`, `install_tool_call_audit`)
  - `app/chat/relay.py:451-466`
  - `src/audit_posture.py` (`MCP_TOOL_POSTURE["admin_change_wait"]`)
  - `tests/test_documentation_api_triple_surface.py`

**Interfaces:**
- Consumes:
  - from Task 7: the 202 body and `GET /api/chat/admin-changes/{id}?wait=N`;
  - from Task 4: `HEADER`, `TOOL_HEADER` and `WAIT_MAX_S`;
  - from Task 1: `HELD_TOOL_NAMES`;
  - from Task 3: `chat_admin_change_eligibility`.
- Produces, in `cli/admin_change_wait.py`:
  - `_clock = time.monotonic`.
  - `pending_request_id(resp: httpx.Response) -> str | None` — the request id when the response is a 202 whose JSON has `status == "admin_change_pending"`.
  - `wait_for(request_id: str, *, budget_s: float = 100.0, expires_at: str | None = None) -> httpx.Response | None`:
    - prints the Global Constraints notice once, to stderr;
    - polls `api_get(f"/api/chat/admin-changes/{id}?wait=25", timeout=35)` and returns the first response whose JSON is not `{"state": "pending"|"approved"}`;
    - when the budget runs out, prints "Still waiting. Run `agnes chat admin-change wait {id}` to keep waiting." and returns `None`.
- Produces, in `cli/client.py`: after the maintenance wait, `_request` runs `if (rid := pending_request_id(resp)): resp = wait_for(rid, expires_at=…) or resp`.
- Produces the CLI command `agnes chat admin-change wait <request-id>`:
  - options `--json` and `--timeout` (default 100), with help text per `command-ux.md`;
  - prints the final status and body;
  - exits 0 when the change executed with a status below 400, 1 otherwise, and 2 while it is still pending.
- Produces, in `foundation_tools`:
  - `current_tool_name: ContextVar[str | None]`.
  - `_AdminChangeWaitTransport(httpx.AsyncBaseTransport)`, wrapping `httpx.AsyncHTTPTransport(verify=_self_call_tls())`. On a 202 with `HEADER`, it polls the wait route with the original `Authorization`, each poll with `timeout=35` and 240 s in total, and returns the final response or the last pending one.
  - `_self_call_client()` returns `httpx.AsyncClient(verify=…, transport=_AdminChangeWaitTransport(...), headers={TOOL_HEADER: name} if name else None)`.
  - The tool `admin_change_wait(request_id: str) -> dict`, annotated read-only: it makes one wait call and returns `{"state", "status", "body"}`.
- Produces, in `tools_generator`:
  - `install_tool_call_audit` sets `current_tool_name` around the call.
  - `_foundation_hidden` and `_visible` list `HELD_TOOL_NAMES` when the caller's foundation token is eligible for writes (`chat_admin_change_eligibility(payload, "POST") == "eligible"`), and still hide every other admin write tool.
- Produces, in the relay: it forwards `x-agnes-admin-change` when present.
- Produces the triple-surface entries:
  - `_COHORT["/api/chat/admin-changes/{request_id}"] = ("chat admin-change wait", "admin_change_wait")`;
  - `_EXEMPT["/api/chat/admin-changes/{request_id}/decision"]`: "browser-only by design: the person decides on the card in their own web session; no CLI or MCP surface may decide";
  - `_EXEMPT["/api/chat/sessions/{chat_id}/admin-changes"]`: "the web card loader; the chat reads its own requests through admin_change_wait and agnes chat admin-change wait".

- [ ] **Step 1: Write the tests.**

```python
# tests/test_chat_admin_change_clients.py  (basic coverage, no DB)
def test_the_cli_waits_and_returns_the_real_response(monkeypatch):
    responses = iter([_json(202, {"status": "admin_change_pending", "request_id": "r1", "expires_at": "2026-11-19T14:05:00Z"}), _json(200, {"state": "pending"}), _json(201, {"id": "d1"})])
    _route_cli_to(monkeypatch, lambda request: next(responses))
    assert api_post("/api/admin/memory-domains", json={}).status_code == 201

def test_the_cli_tells_how_to_keep_waiting(monkeypatch, capsys):
    _route_cli_to(monkeypatch, lambda request: _json(202, {"status": "admin_change_pending", "request_id": "r1"}) if request.method == "POST" else _json(200, {"state": "pending"}))
    monkeypatch.setattr("cli.admin_change_wait._clock", _fast_clock())
    assert api_post("/api/admin/memory-domains", json={}).status_code == 202
    assert "agnes chat admin-change wait r1" in capsys.readouterr().err

async def test_the_tool_transport_waits_for_the_outcome():
    transport = _AdminChangeWaitTransport(httpx.MockTransport(_held_then(201)))
    async with httpx.AsyncClient(transport=transport) as client:
        assert (await client.post("http://agnes/api/admin/memory-domains", json={})).status_code == 201

# tests/db_pg/test_chat_admin_change_tools_pg.py  (pg_only, basic coverage)
def test_an_eligible_chat_lists_the_held_admin_write_tools_and_no_other(admin_change_world):
    names = _tool_names(admin_change_world.foundation_headers())
    assert HELD_TOOL_NAMES <= names
    assert not (_admin_write_tool_names() - HELD_TOOL_NAMES) & names
```

`_route_cli_to(monkeypatch, handler)` patches `cli.client.get_client` to return `httpx.Client(transport=httpx.MockTransport(handler), base_url="http://agnes")`.

- [ ] **Step 2: Run the tests and expect failure.**

```bash
eval "$T tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py"
```

- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests and lint; expect all to pass.**

```bash
eval "$T tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py tests/test_documentation_api_triple_surface.py tests/test_mcp_tool_parity.py tests/test_native_foundation_mcp.py tests/test_cli_maintenance.py tests/test_relay.py tests/test_chat_relay.py tests/test_audit_catalog.py"
.venv/bin/ruff check cli/admin_change_wait.py cli/client.py cli/commands/chat.py app/api/mcp/foundation_tools.py app/api/mcp/tools_generator.py app/chat/relay.py src/audit_posture.py tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py
```

- [ ] **Step 5: Commit.**

```bash
git add cli/admin_change_wait.py cli/client.py cli/commands/chat.py app/api/mcp/foundation_tools.py app/api/mcp/tools_generator.py app/chat/relay.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/test_chat_admin_change_clients.py tests/db_pg/test_chat_admin_change_tools_pg.py
git commit -m "feat(cli,mcp): TEAG-2262 wait for a held admin change; list holdable admin write tools in an eligible chat" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Docs, user docs, glossary, changelog

Size M. Per-task review: final review only.

**Files:**
- Create: `docs/adr/0019-server-held-admin-changes-from-chat.md`, `changelog.d/teag-2262-chat-admin-writes.md`
- Modify:
  - `docs/adr/0012-native-sandbox-foundation-mcp.md` (an amended consequence)
  - `docs/RBAC.md` (`### Admin rights in a chat`, `:772`)
  - `docs/cloud-chat.md` (`## Security model` → approval gate, and the broker paragraph)
  - `docs/feature-flags.md` (a new row, and the `chat_broker_admin_reads` row's "Admin MUTATIONS are always refused" at `:468`)
  - `docs/agents.md` (one line: agent sessions other than the person's own unrestricted agent are never eligible)
  - `app/user_docs/admin-access.md`, `app/user_docs/approval-cards.md`, `GLOSSARY.md`

- [ ] **Step 1: Write each file** from spec §6 and this plan's corrections.
  - **ADR 0019:**
    - context (spec §2);
    - decision (approach A);
    - the never list and decisions 1–5;
    - consequences: request bodies sit at rest, encrypted, for at most the expiry plus one hour; read-then-leak is unchanged; the approval is only as strong as the browser origin, hence decision 5.
  - **RBAC:** the classes, the never categories and the eligibility rules.
  - **Feature flags:** a `chat_admin_writes` row in the format of the `chat_admin_reads` row, linking this PR.
  - **`admin-access.md`:** a section "Admin changes from your chat" covering what the card shows, **Run it** and **Don't run**, the five-minute expiry, what is never possible, and the outside-content warning.
  - **`approval-cards.md`:** the admin change card next to the other cards.
  - **Glossary:** "Admin change request — a write that a chat asked to make with the person's admin rights; the server holds it until the person runs it, declines it, or it expires."
  - **Changelog fragment:** under "Added", naming the switch, with no tracker ids in operator text.
  - No C4 change: there is no new process, datastore or outside system.
- [ ] **Step 2: Check.**

```bash
$PY scripts/verify_syncmap.py
eval "$T tests/test_changelog_integrity.py tests/test_api_docs_coverage.py"
```

- [ ] **Step 3: Commit.**

```bash
git add docs/adr/0019-server-held-admin-changes-from-chat.md docs/adr/0012-native-sandbox-foundation-mcp.md docs/RBAC.md docs/cloud-chat.md docs/feature-flags.md docs/agents.md app/user_docs/admin-access.md app/user_docs/approval-cards.md GLOSSARY.md changelog.d/teag-2262-chat-admin-writes.md
git commit -m "docs: TEAG-2262 admin changes from a chat: ADR, RBAC, cloud chat, flags, user docs, glossary" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Branch gate, push, live verification

Size M.

- [ ] **Step 1: Check the integration.** Run `git fetch origin`. If `origin/zs/teag-2262-admin-rights-in-chat` moved, merge it (never rebase a pushed branch). Then run `$PY scripts/dev/renumber_migration.py --base origin/zs/teag-2262-admin-rights-in-chat` and confirm that `cat migrations/HEAD` shows this branch's revision.
- [ ] **Step 2: Run the one local gate.** Every check must pass. Never pipe pytest into `tail` before a push; keep the exit code.

```bash
$PY scripts/verify_syncmap.py
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -m pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q -p no:cacheprovider
AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $PY -m pytest tests/ connectors/ --lane guards --tb=short -n 4 -q -p no:cacheprovider
PG_FILES="tests/db_pg/test_chat_admin_change_requests_pg.py tests/db_pg/test_chat_admin_change_service_pg.py tests/db_pg/test_chat_admin_change_hold_pg.py tests/db_pg/test_chat_admin_change_decide_pg.py tests/db_pg/test_chat_admin_change_tools_pg.py tests/db_pg/test_alembic_roundtrip.py tests/db_pg/test_agent_exchange_guard_pg.py tests/db_pg/test_agent_settings_changes_pg.py tests/db_pg/test_chat_pg.py tests/db_pg/test_chat_steering_pg.py tests/db_pg/test_agent_delegation_pg.py tests/db_pg/test_copilot_routing_pg.py tests/db_pg/test_data_app_files_api_pg.py tests/db_pg/test_admin_document_reads_pg.py"
eval "$T ${=PG_FILES}"
eval "$T tests/test_chat_admin_change_posture.py tests/test_chat_admin_change_clients.py tests/test_chat_manager.py tests/test_broker_routes.py tests/test_native_foundation_mcp.py tests/test_chat_frames_contract.py tests/test_documentation_api_triple_surface.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_switches.py tests/test_admin_server_config.py tests/test_openapi_snapshot.py"
```

For the web, run the Shared commands checks over `src/features/chat`, plus `./node_modules/.bin/vitest run src/features/chat` and `./node_modules/.bin/oxfmt --check .`. Remove the symlink afterwards.

- [ ] **Step 3: Push and update the PR body.**
  - Before pushing, check the PR with `gh pr view <N> --json state,baseRefName`; the owner may merge or retarget it between turns.
  - Push, then run `pr_next_step`:

```bash
git push origin HEAD
python3 scripts/dev/pr_next_step.py <N>
```

  - Update the PR body with: what changed and why; the corrections list above; how the routes the rules did not settle were classified as never; each test with its rule-13 exception; how the change was verified.
  - Keep the PR a draft.
- [ ] **Step 4: Verify live** with the `verify-agnes-app` skill (a local Postgres run; the skill's notes on `postgresql@16` and the throwaway venv apply).
  - **Setup:**
    - Overlay `features.chat_admin_writes`, `features.chat_admin_reads` and `chat.broker_admin_reads: true`, plus a vault key. For the expiry case, also set `chat.approval_timeout_seconds: 30`, and restore it afterwards.
    - Sign in as an admin in the browser pane, open a web chat, and note its session id.
    - Drive the chat side with a broker ticket for that session (`ticket_repo().mint(session_id, "main", ttl_seconds=600)` through `python -c` in the server's environment), against `POST /api/broker/agnes-api`.
    - If a docker sandbox is available, use the real `agnes admin` CLI in the chat instead, on both harnesses.
  - **Run these cases:**
    1. **Held write, end to end.**
       - Send `{"method": "POST", "path": "/api/admin/memory-domains", "body": {"name": "Churn", "slug": "churn"}}` and expect `202`.
       - The card appears in the browser with the summary, the expiry and the body disclosure.
       - Click **Run it**; the card shows "Ran: 201 Created".
       - `GET /api/chat/admin-changes/<id>?wait=5` with the ticket returns 201, and the domain exists.
       - The audit row carries `broker_session_id` and `admin_change_request_id`.
    2. **Decline.**
       - Send a second request and click **Don't run**; the card shows "You declined", and the wait answers 403 `admin_change_declined`.
       - Send the same request again; it gets 403 `admin_change_recently_declined` and no card.
    3. **Expiry.** Send a third request and do not click for 30 s. The card shows "Expired, nothing changed", and a decision from the browser answers 410.
    4. **Never.** Send `{"method": "POST", "path": "/api/admin/groups", "body": {"name": "x"}}`. It gets 403 `admin_change_never` and no card, and a `chat.admin_change.refuse` row records `never:authority_graph`.
    5. **Phone width.** Use `resize_window` with the preset `mobile` and reload. A pending card stacks its buttons and wraps the body. Then reset to `desktop`.
  - Record screenshots of cases 1–4 for the PR body. Nothing is posted outside the PR without the owner's go-ahead.
- [ ] **Step 5: Remove the worktree** once the branch is merged or abandoned: run `git worktree remove .worktrees/teag-2262-admin-writes` from the main checkout.
