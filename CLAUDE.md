# Agnes — AI Harness

Source-available, self-hosted AI harness for organizations — governed data access, agent profiles with a public agent API, skills marketplace, corporate memory, hosted data apps, and agent surfaces (web chat, Slack, Telegram, MCP, CLI). The data engine extracts data from sources into DuckDB, serves via FastAPI, and distributes parquets to analysts who use Claude Code for local analysis; app-state runs on DuckDB or Postgres, single-process or role-split (api/gateway/worker).

Full documentation index: [`docs/README.md`](docs/README.md).

## Rules every code change follows

Five rules apply to every change in every subsystem. Each links to its full
section — read it before writing code the rule touches. Reviewers (the
`/agnes-review` team and Devin, via [`REVIEW.md`](REVIEW.md)) treat a
violation of the first four as blocking; the fifth is advice they
recommend, never a merge block.

- **On-prem parity.** The same code runs on the managed cloud fleet and on
  a customer's own infrastructure. A new dependency on a cloud provider's own
  service (Secret Manager, a native storage SDK, a managed queue, the metadata
  server, …) needs explicit approval first, and the PR says how on-prem gets
  the feature. → [Cloud-agnostic by default — on-prem parity](#cloud-agnostic-by-default--on-prem-parity)
- **No comments in code.** Added or changed lines carry no comments; the why
  goes in the PR description. → [No comments in code](#no-comments-in-code)
- **Configuration and secrets are runtime-resolved.** A setting is an
  `instance.yaml` key an admin edits in `/admin/server-config`; a secret is a
  vault row set through a write-only admin endpoint; both are read on every
  call. No new environment variable, Terraform variable, Secret Manager entry
  or `.env` line. → [New configuration values and secrets](#new-configuration-values-and-secrets--runtime-resolved-no-restart)
- **New features ship behind a rollout switch.** A change a user, admin or
  agent can newly see or use (or that changes how an existing capability
  behaves for them) is gated by a `Switch` with `purpose="rollout"`,
  `default=False`, an `issue` and an `introduced` date, decided before the
  first line is written. Bug and security fixes, copy, refactors, tooling,
  tests and docs are not features. → [New features ship behind a rollout switch](#new-features-ship-behind-a-rollout-switch)
- **Tests are the exception, not the default.** A change is verified by
  running it. A new test is written only as basic coverage of a new or
  uncovered feature or under one of five named exceptions, and the PR
  description names which; a test broken by an intended change is updated when
  the use case it protects still holds and deleted when it pinned an incidental
  detail. TDD applies only to a test this rule allows. → [Tests are the exception, not the default](#tests-are-the-exception-not-the-default)

Two habits keep those rules holding. **Existing code is not precedent:** a
neighbour that breaks a rule is the thing to migrate, not the pattern to copy,
and every need has one paved path ([`REVIEW.md` → Paved paths](REVIEW.md#4-paved-paths)).
→ [Existing code is not precedent](#existing-code-is-not-precedent). **A
repeated mistake is fixed in structure, not in prose:** make it impossible,
then make CI fail on it, and only then write a rule.
→ [A repeated mistake is fixed in structure](#a-repeated-mistake-is-fixed-in-structure-not-in-prose)

## First-Time Setup

When a user opens this project for the first time, guide them through interactive setup. Ask for:

1. Company domain (e.g. `acme.com`) — used for Google OAuth
2. Data source type — `keboola` / `bigquery` / `local` (`csv` is an accepted
   alias for `local`; there is no CSV *connector*, so it means "no external
   source" — see [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md))
3. Instance name (e.g. `Acme Data Analyst`)

Then: copy `config/instance.yaml.example` → `config/instance.yaml` and fill it in, copy `config/.env.template` → `.env` and add data-source credentials, and register tables via the admin API (`POST /api/admin/register-table`) or the web UI at `/admin/tables`.

Full step-by-step (local dev, Docker, TLS) lives in [`docs/QUICKSTART.md`](docs/QUICKSTART.md) and [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md). New-instance GCP deployment is [`docs/ONBOARDING.md`](docs/ONBOARDING.md).

## Project Structure

```
├── src/                    # Core engine
│   ├── db.py               # DuckDB schema (system.duckdb, analytics.duckdb)
│   ├── orchestrator.py     # SyncOrchestrator — ATTACHes extract.duckdb files
│   ├── repositories/       # DuckDB-backed CRUD (sync_state, table_registry, users, etc.)
│   ├── profiler.py         # Data profiling
│   └── data_apps/          # Hosted data-apps registry: config.json + container spec builders
├── app/                    # FastAPI application
│   ├── main.py             # App setup, router registration
│   ├── api/                # REST API (sync, data, catalog, admin, auth)
│   └── web/                # HTML dashboard routes
├── connectors/             # Data source connectors (extract.duckdb contract)
│   ├── keboola/            # Keboola: extractor.py (DuckDB extension) + client.py (fallback)
│   ├── bigquery/           # BigQuery: extractor.py (remote-only via DuckDB BQ extension)
│   ├── jira/               # Jira: webhook + incremental parquet → extract.duckdb
│   ├── databricks/         # Databricks: SQL-warehouse materialization, per-query remote execution, UC metric-view sync
│   ├── snowflake/          # Snowflake: materialized extracts + per-query remote execution (DuckDB community extension)
│   ├── sharepoint/         # SharePoint: document crawl + ACL sync (rows describe documents, not tables)
│   ├── mcp/                # Universal MCP connector: ingests data from any external MCP server
│   ├── internal/           # Agnes serving its own telemetry tables through the same query plumbing
│   └── llm/                # Provider-agnostic structured-extraction LLM client (Anthropic, OpenAI-compatible, Vertex)
├── cli/                    # CLI tool (`agnes pull`, `agnes query`, `agnes admin`)
├── app/auth/               # Authentication (FastAPI-based providers)
├── services/               # Standalone services (scheduler, telegram_bot, apps_runner sidecar, etc.)
├── infra/                  # Terraform: reusable `modules/customer-instance` (VM, startup script, systemd units)
├── scripts/                # Utility + migration scripts (`ops/` = VM-side host scripts)
├── config/                 # Configuration templates (instance.yaml.example)
├── docs/                   # Documentation + metric YAML definitions
└── tests/                  # Test suite
```

**Architecture map: the C4 model.** [`docs/c4/`](docs/c4/) is a C4 model of
Agnes: containers, their components and the relationships between them.
[`docs/c4/MODEL.md`](docs/c4/MODEL.md) lists every container and component with
what it does, what it uses and what uses it, and `python3 scripts/c4.py show
<id>` prints one element — read it before changing a component. A change that
adds a component, a relationship, a process, a datastore or an outside system
updates the model in the same PR and runs `python3 scripts/c4.py generate`.
Rules: [`docs/c4/README.md`](docs/c4/README.md).

**Where instances run.** This repo builds the image and the reusable
Terraform module; it does not deploy anything. The Keboola-operated instances
are defined in the private fleet repository `keboola/agnes-fleet` (one file per
instance, releases and platforms, runbooks for deployments still released by
hand). Releasing to an instance or changing what the fleet manages for it
(release, platform, release channel, machine, fleet secrets) is fleet work;
runtime settings an admin changes in `/admin/server-config` stay on the
instance. A change here to `infra/modules/customer-instance/`, the VM startup
script or the release channels reaches every fleet instance once the fleet
adopts the release or infra tag carrying it. See
[`docs/ecosystem-map.md`](docs/ecosystem-map.md) → *Pattern C*. Not every
Keboola-operated instance is in the fleet: Keboola's own internal dev and
production instances live in a separate private infra repository, described in
[`docs/ecosystem-map.md`](docs/ecosystem-map.md) → *Keboola's own instances*,
together with how an instance's worker lanes are switched on and how to check
them. No access to the repository that defines an instance: ask its operator,
do not guess how the instance is deployed.

## Architecture: extract.duckdb Contract

Every data source produces the same output:
```
/data/extracts/{source_name}/
├── extract.duckdb          ← _meta table + views
└── data/                   ← parquet files (local sources only)
```

The SyncOrchestrator scans `/data/extracts/*/extract.duckdb`, ATTACHes each into master `analytics.duckdb`, and creates views.

```
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│   Keboola    │  │   BigQuery   │  │   Jira       │
│  extractor   │  │  extractor   │  │  webhooks    │
│ (DuckDB ext) │  │ (remote BQ)  │  │ (incremental)│
└──────┬───────┘  └──────┬───────┘  └──────┬───────┘
       │                 │                 │
       ▼                 ▼                 ▼
   extract.duckdb    extract.duckdb    extract.duckdb
   + data/*.parquet  (views → BQ)      + data/*.parquet
       │                 │                 │
       └─────────────────┼─────────────────┘
                         ▼
              SyncOrchestrator.rebuild()
              ATTACH → master views in analytics.duckdb
                         │
              ┌──────────┴──────────┐
              ▼                     ▼
          FastAPI                  CLI
          (serve)               (agnes pull)
```

Source modes (per-table `query_mode`):
- **Batch pull** (Keboola, `local`): DuckDB extension downloads to parquet, scheduled.
- **Remote attach** (BigQuery, `remote`): DuckDB BQ extension, no download, queries go to BQ.
- **Materialized SQL** (`materialized`): scheduler runs admin-registered SQL through DuckDB and writes the result to a parquet under `/data/extracts/<source>/data/`. Distributed via the same manifest + `agnes pull` flow as local tables. BigQuery cost guardrail: `data_source.bigquery.max_bytes_per_materialize` (default 10 GiB; `0` disables). Databricks rows (`source_type=databricks`) run on the SQL warehouse via the Statement Execution API — incl. `MEASURE()` queries over Unity Catalog metric views — result-size-capped by `data_source.databricks.max_bytes_per_materialize`.
- **Real-time push** (Jira): webhooks update parquets incrementally.

Which engine runs a `query_mode='remote'` statement is decided in one place
(`src/remote_engines.py`): it detects the registered remote rows a statement
touches per engine, refuses a statement straddling two (`remote_cross_engine_
unsupported`), and hands off to that engine's own guard + rewrite + transport.
BigQuery's live in `app/api/query.py` (dry-run cost cap, `bigquery_query()`
push-down); Databricks's in `connectors/databricks/remote.py` (no dry-run
exists, so `max_bytes_per_remote_query` caps *returned* bytes via the API's
`byte_limit` and a capped result is refused, never returned short). A
Databricks remote statement cannot join server-side-only data unless the
experimental Unity Catalog ATTACH (`data_source.databricks.attach_enabled`,
default off) gives DuckDB a local view.

### Remote table support (`_remote_attach`)

Moved to [`.claude/rules/remote-table-support.md`](.claude/rules/remote-table-support.md); Claude Code loads it when you touch `src/remote_attach*.py`, `src/sync_state_key.py`, `src/remote_engines.py`, `src/orchestrator.py`, `src/remote_extension_prewarm.py`, `src/repositories/table_registry*.py`, `connectors/*/extract_init.py`, `connectors/bigquery/extractor.py`, `src/db.py`, `src/orchestrator_security.py`, `src/ducklake_session.py`, `connectors/*/attach.py`, `connectors/*/remote_attach.py`, `connectors/keboola/extractor.py`, `src/repositories/sync_state_pg.py`, `app/api/sync.py`, `src/scheduler.py`.

### Semantic layer (Apache Ossie documents)

Moved to [`.claude/rules/semantic-layer.md`](.claude/rules/semantic-layer.md); Claude Code loads it when you touch `src/semantic/**`, `src/semantic_validation.py`, `app/api/semantic*.py`, `connectors/*/semantic*.py`, `src/repositories/semantic_models*.py`, `src/repositories/semantic_sources*.py`, `services/scheduler/__main__.py`, `app/api/keboola_semantic_layer_refresh.py`, `src/repositories/semantic_health*.py`, `src/repositories/semantic_feedback*.py`.

### Agent profiles & agent-as-API

Named, scoped agents layered over a user's own stack — CRUD/scope/PAT issuance
at `/api/v1/agents*` (`agnes agent …` CLI, `/agents` builder page) and a
one-shot runtime call at `POST /api/v1/agents/{slug}/responses`. A
`'selected'`-scoped agent's effective authority (owner grants ∩ agent scope,
and ∩ the caller's own grants when a non-owner runs a shared agent)
is enforced live at every brokered request via a restricted `AgentPrincipal`
— never merely computed/audit-recorded — so an agent (or its PAT) can never
reach beyond its declared scope or inherit its owner's admin authority. The secret
broker enforces each agent's pinned model and `token_budget_monthly`
(`429 budget_exhausted`) before forwarding to the LLM. Each agent also keeps
a private memory notebook (`memory_write_mode`: `off`/`propose`/`auto`)
materialized into its sandbox pre-spawn, filtered to the run's reader: a
non-owner caller gets only the notes their own runs wrote and the ones the
owner shared (`written_by_user_id`/`shared_at`, PG-only); owners inspect/approve/archive/
delete via `/api/v1/agents/{id}/memories` or `agnes agent memory …` (the
`/agents` builder has no memory panel yet). `agnes chat <slug>` is a streaming terminal client
over the multi-turn session API (AG-UI SSE) — a pure `/api/v1` caller, no
privileged backchannel. A live, user-driven agent turn can also mid-turn
**@delegate** one sub-request to another agent the caller may run (depth-1,
one delegation per turn) — a `delegate_to_agent` in-sandbox tool reaches
`POST /api/v1/agents/{slug}/delegate`, which spawns the delegate as a fresh
child session under the ORIGINAL CALLER's identity
(`ChatManager.handle_delegation`), never A's or B's owner, so the delegate's
row-level access policies bind to the caller, never a wider identity —
the exact `AgentPrincipal` mechanism above, reused rather than reinvented.
Design:
[`docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md`](docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md).

### Native chat runtime (opt-in per instance)

Two chat providers share one web/Slack surface, chosen per instance by the
`chat_provider` switch (`chat.provider` / `AGNES_CHAT_PROVIDER`, default
`kai-agent`, restart effect): the embedded kai-agent engine, which owns its
agent loop and remote sandbox, and `docker`, the native runtime — the Claude
Agent SDK runs inside a container the apps-runner sidecar spawns, while Agnes
keeps identity, broker credentials, live grants, model pinning, budgets, usage
and conversation replay. `chat.llm.model` is resolved per turn; a pinned
agent model wins.

**Everything native is gated on the provider shape** — `provides_own_credentials
is not True` in `ChatManager`, `native_session_context` in `WorkdirManager` —
so an instance that keeps `kai-agent` runs exactly the code it ran before the
native runtime existed. Enabling `docker` on an instance is deployment work
(the `customer-instance` module's per-VM `chat_provider` provisions apps-runner,
the sandbox image and `AGNES_INTERNAL_URL`); saving the switch alone on a
default VM fails the boot gates loudly.

**Provider handoff preserves the conversation ID and persisted transcript**
(`app/chat/runtime_handoff.py`). Durable per-chat state tracks runtime generations;
a new engine UUID prevents an earlier Kai process from resuming stale context after
another native period. Full paginated history, including message parts and tool
calls, accompanies a bounded prompt excerpt. Shared and channel workspaces retain
user files during handoff. Native mode never contacts Kai to recover files.

**Existing Kai workspaces require preparation before enabling native mode.** The
operator must quiesce source writers and import a complete workspace archive using
`scripts/ops/prepare_chat_runtime.py`. Missing, stale or invalid snapshots block
the affected chat instead of silently starting empty. Kai's browser API is not a
complete export protocol. Managed configuration is retained in the private recovery
archive but regenerated in the active workspace, so custom skills and scripts in
managed roots require explicit migration. Every later Kai-to-native switch needs
a fresh export. See [`docs/native-runtime-workspace-transfer.md`](docs/native-runtime-workspace-transfer.md)
for the supported file types, limits and recovery procedure; fully automatic
zero-loss switching is not yet supported.

### Artifacts

Self-contained HTML/Markdown documents published at a stable link on a
dedicated host (`artifacts.host`), with versions, Reader/Commenter/Editor
sharing, passage and document comments, password-protected public links,
live data, watches and versioned design systems — off by default,
PG-only. See [`docs/artifacts.md`](docs/artifacts.md) and
[`docs/superpowers/specs/2026-09-15-publications-design.md`](docs/superpowers/specs/2026-09-15-publications-design.md).

### User documentation (`app/user_docs/`)

The end-user guide ships inside the image and is served by every instance at
`/documentation`, `GET /api/documentation[/{slug}]`, `agnes docs list|show`
and the MCP tools `documentation_search`/`documentation_get` — the last is
how the chat agent answers "how do I…?". Pages are Markdown with front
matter; a page behind a switch declares `requires:` and disappears with its
feature, `{{ brand }}` follows the instance's branding, and no page gives
directions by screen position (navigation differs per instance) — it names
the page and links its path. **A user-visible change updates its page in the
same PR** (CONTRIBUTING.md sync-map). The pages live under `app/`, not
`docs/`, because `.dockerignore` drops `docs/` from the image. Rules:
[`docs/user-documentation.md`](docs/user-documentation.md).

### Session analysis (conversation facet extraction)

Moved to [`.claude/rules/session-facet-analysis.md`](.claude/rules/session-facet-analysis.md); Claude Code loads it when you touch `src/session_analysis/**`, `services/session_processors/**`, `app/worker/kinds_session_*.py`, `app/api/admin_session_analysis.py`, `services/scheduler/__main__.py`, `src/repositories/session_facets*.py`, `src/repositories/session_topics*.py`, `src/repositories/session_facet_embeddings_pg.py`, `app/api/admin_sessions.py`.

## Configuration

Instance-specific config: `config/instance.yaml` (see example).
Environment variables: `.env` (never committed).
Table definitions: DuckDB `table_registry` table in `system.duckdb`.

## Development

```bash
# Setup
python3 -m venv .venv && source .venv/bin/activate
# `extraction` + `session-analysis` are not optional for the test lanes: the
# image installs both and CI's test shards install `dev server extraction`
# (`.github/workflows/ci.yml`), so without them tests fail locally with
# `extraction_dependencies_missing` while CI is green.
uv pip install ".[dev,server,extraction,session-analysis]"
# Changed a dependency in pyproject.toml? Re-lock and commit uv.lock — the
# image and CI install from the lock and CI's lock-check is blocking.
uv lock

# Frontend toolchain (only if you touch web/): node >= 22 + corepack pnpm
pnpm --dir web install && pnpm --dir web check

# Run FastAPI locally
uvicorn app.main:app --reload

# A DOCUMENTATION-ONLY change needs no lane at all. Run the cheap guards that
# actually cover docs and stop there — they finish in seconds:
#   python3 scripts/verify_syncmap.py
#   .venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py \
#                    tests/test_ci_docs_only_change.py -q
# A lane over prose buys nothing CI is not about to compute, and on a shared
# host it is actively harmful: an over-parallelised lane produces phantom
# failures that cost more to disprove than the run was worth.
#
# What "documentation-only" means to CI: `scripts/ci/ci_scope.py` treats a
# pull request or merge-queue entry as markdown-only when every changed path is
# a root-level `*.md`, `LICENSE`, a `*.md` under `docs/`, `.claude/` or
# `changelog.d/`, or any file under `docs/product/product-pages/` (the product
# pages and their generator, published as artifacts, never shipped or tested
# by the suite). Such a diff skips the test matrices and `docker-build` and
# runs only the `docs-tests` job: the test files whose string literals name the
# changed tree (or a `*.md` glob), plus the fixed doc guards. A non-markdown
# file under `docs/` or `.claude/`, or a markdown file that non-test Python
# code names (`docs/api-reference.md` is rendered by the web and CLI, root
# `CLAUDE.md`/`README.md` are named too), is a code change. `release.yml` keeps
# its own, older rule (`scripts/ci/docs_only_change.py`) for whether to build
# an image.
#
# What CI runs for a code change depends on the event:
# - draft pull request: a LIGHT lane — the smoke set on the smallest shards,
#   `Web`, `lint` and `lock-check`; no `docker-build`, no
#   `cli-wheel-clean-install`. Marking it ready (`ready_for_review`) runs the
#   full PR lane below; the `full-ci` label opts a draft into the full suite.
# - ready pull request: the SMOKE set plus the IMPACTED lane — the
#   test files `scripts/dev/impacted_tests.py` selects for the diff, sharded by
#   recorded runtime; code no test names runs the smoke set alone; `Web` only
#   when `web/` or the OpenAPI snapshot changed; `docker-build`,
#   `cli-wheel-clean-install` and `lock-check` always. Never the full suite:
#   when the selector refuses (a merge magnet such as `src/db.py`,
#   `tests/conftest.py` or `app/main.py`, a selection over 25% of the recorded
#   runtime, a path outside `src/ app/ cli/ connectors/ services/ scripts/
#   tests/ web/ docs/c4/` and the C4 figures `docs/diagrams/agnes-c4-*` —
#   workflows, `migrations/`, `config/`, `pyproject.toml`, ...) it runs a
#   SAMPLE: the smoke set, the changed test files, and ~30% of the recorded
#   runtime of every area the diff touches (all areas for a merge magnet),
#   chosen deterministically per head SHA. The `full-ci` label is the explicit
#   human opt-in to the full suite on a PR (adding it re-runs CI).
#   With the repository variable `PR_SELECTION=coverage` a ready PR runs
#   `scripts/ci/coverage_select.py` instead (the latest `coverage-map`
#   artifact plus `scripts/ci/selection_rules.json`), sharded by test id;
#   unset keeps the impacted lane and sample above. Full-suite triggers, the
#   docs lane and the `full-ci` label are unchanged.
# - merge queue, push to `main`/`integration`/`feature/**`, nightly schedule,
#   manual dispatch: the FULL suite (10 `test-shard` + 10 `test-pg` jobs). The
#   merge queue is the gate that tests everything before anything lands.

# Run tests. Locally you run a LANE, not the whole suite — the full ~24 000
# tests are CI's job in the merge queue (see CONTRIBUTING.md → "Test lanes").
# `connectors/` is always included: every connector keeps its tests beside the
# code and `tests/` alone silently skips them.
#
# ACTIVATE THE VENV — `.venv/bin/pytest` alone is not enough. Some tests shell
# out to host scripts (e.g. scripts/ops/agnes-compose-file.sh) that ask
# whichever `python3` is on PATH for PyYAML; without the venv activated that
# is the system python, which has none, and tests/test_startup_chat_egress_
# profile.py then fails locally while CI (python3-yaml preinstalled) is green.
source .venv/bin/activate
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q          # the local gate: the smoke set, one to two minutes
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q   # optional: what your diff touches
.venv/bin/pytest tests/test_<what_you_changed>.py -q                         # or the files themselves, by path

# That is the whole local gate. A broad run — the fast lane, the whole suite,
# or an impacted lane whose diff is too broad to target (a merge magnet) —
# stops before collection with a pointer back here: CI runs the smoke set and
# the impacted lane (or a stratified sample) on every PR and the full suite in
# the merge queue. Push and read CI.
# `--broad-local` overrides the stop, for reproducing a CI failure only:
.venv/bin/pytest tests/ connectors/ --broad-local --tb=short -n 4 -q

# Locally `-n auto` is capped at 6 workers (each is a ~430 MB process). Many
# sessions share one laptop: do not raise the cap, and do not re-run a lane
# because `main` moved — CI tests that head anyway.

# Trigger sync manually
curl -X POST http://localhost:8000/api/sync/trigger

# Docker
docker compose up
```

### Writing tests: never build the app per test

When a test is allowed at all ([Tests are the exception, not the default](#tests-are-the-exception-not-the-default)),
a function-scoped fixture must NOT call `create_app()` — it measures ~430 ms,
which for most API tests dwarfs the test itself. Request the session-shared
**`shared_app`** fixture instead, or **`seeded_app`** when you also want the
four seeded role users and their tokens:

```python
@pytest.fixture
def my_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))   # isolation still per-test
    return TestClient(shared_app)
```

Per-test isolation is unaffected: repositories read `DATA_DIR` at call time, so
redirecting it in the fixture body still gives each test its own state. Use
`seeded_app_fresh` only when the test runs the ASGI lifespan itself, GETs
`/uploads/...`, or asserts on app construction. `tests/test_shared_app_contract.py`
enforces this and names the fix when it fails.

### Parallel Claude Code worktrees

Use `scripts/dev/worktree-spawn.sh` when starting a second Claude Code session for
parallel work. It creates an isolated Git worktree under `.worktrees/<branch-slug>`
while symlinking shared local state (`user/`, `.venv/`, `.env`, `data/`) back to
the main checkout.

```bash
scripts/dev/worktree-spawn.sh <branch-name> [base-branch]

# Example: create a feature branch from latest main
scripts/dev/worktree-spawn.sh fix/auth-redirect origin/main
cd .worktrees/fix-auth-redirect
```

Worktrees Claude Code creates on its own (`.claude/worktrees/<name>`, from the
desktop app or `isolation: "worktree"`) get the same links: a `SessionStart`
hook in `.claude/settings.json` runs `scripts/dev/worktree-link-shared.sh` on
every session start (a no-op in the main checkout). The script is idempotent,
links only what the worktree lacks and the main checkout has, and never
replaces a real directory or file, so a worktree with its own `.venv` keeps it.
Run it by hand to repair an older worktree:
`scripts/dev/worktree-link-shared.sh <worktree-dir>`. A worktree that already
holds a stub `.venv` (left by an earlier `uv run` — no `bin/` inside) is not
relinked, since the script never replaces an existing directory: `rm -rf .venv`
in that worktree first. The links point at the
same single-writer state as the main checkout, so the rule below applies to
these worktrees too.

Keep only one writer active for DuckDB-backed state at a time. Do not run
`agnes pull`, `agnes push`, migrations, or other DuckDB-writing commands
concurrently across worktrees. For parallel Docker Compose stacks, set a
unique project name first:

```bash
export COMPOSE_PROJECT_NAME=agnes-<branch-slug>
```

When the side work is done, remove the worktree and delete the branch after it
has been merged:

```bash
git worktree remove .worktrees/<branch-slug>
git branch -d <branch-name>
```

### Local sync & Claude Code hooks

`agnes pull` is the canonical analyst-side distribution path: pulls the RBAC-filtered manifest from the server, downloads parquets whose MD5 changed (skipping `query_mode='remote'` rows), rebuilds local DuckDB views over them. `agnes push` mirrors it for the upload direction (sessions, CLAUDE.local.md).

`agnes init` writes Claude Code hooks into `<workspace>/.claude/settings.json`:

- `SessionStart` → one detached `agnes update --quiet` — the unified convergence: self-upgrade the CLI, apply the workspace template, re-assert the Agnes-owned hooks/statusLine/commands, refresh marketplace plugins, record the workspace's content-export policy, and `agnes pull` fresh parquets. It never uploads session content or `CLAUDE.local.md`: that is `agnes push`, run by SessionEnd and governed by the workspace policy in `.claude/agnes/content-export.json` (`agnes init` writes it on; `agnes update` records it on once for an older workspace; `false` makes every `agnes push` a no-op for content). Run in the background (`( nohup … & )`) so it never blocks session start; a freshly-installed CLI binary activates next session. A second, synchronous entry, `agnes statusline --session-start`, reads the previous run's report and, only when it carries a problem (a failed step, an expiring or expired token), hands it to Claude as `additionalContext` so the user is told; it prints nothing otherwise.
- `SessionEnd`   → `agnes push --quiet` — uploads session jsonl + `CLAUDE.local.md` to the server

All trail with `; true`; the update and the push run detached (`( nohup … & )`) so a server outage or slow sync never blocks a session. Workspace-level (not user-home) so the hooks fire only when Claude Code opens this analyst workspace. `agnes update` is also the recommended manual command to repair a broken install or pick up a new release; it holds a single-instance lock so only one runs at a time. Engineers who work across many repos can enable the user-scope layer — skills + data everywhere — with `agnes global enable`; see [docs/global-distribution.md](docs/global-distribution.md).

Admin RBAC for auto-sync flows through data packages (per-table `resource_grants` no longer surface tables in analyst manifests): the admin adds `query_mode IN ('local', 'materialized')` tables to a data package and grants the package to one of the analyst's groups; how the package then joins the analyst's stack depends on `features.stack_auto_membership` (default **on** since Wave 0, 2026-08). Auto-membership (the default): every granted package — required or available — is in the stack immediately, and a subscription (`agnes stack add data_package <id>`) only controls whether `agnes pull` keeps a local copy (required packages are always local). Classic (the explicit `false` opt-out, fully supported and it always wins): membership itself is `required ∪ subscribed` — an available grant surfaces only once the analyst subscribes (`agnes stack browse` / `agnes stack add`). Either way its tables land in their manifest for `agnes pull` to download. No per-user sync config; the admin layer plus the user's stack are the source of truth.

## Business Metrics

Standardized metric definitions live in DuckDB (`metric_definitions` table). Import the starter pack with `agnes admin metrics import docs/metrics/`.

That import is upsert-only, so the registry grows but never shrinks. When a directory is the source of truth (a generated export rather than hand-authored files), `--prune` reconciles instead: it deletes the metrics this importer previously wrote that the directory no longer contains. The scope is keyed on the writer (`source='yaml_import'`, narrowed by `--source-ref <label>` when several exports share one instance), so a metric authored in the UI or created by a connector is out of reach by construction. Run `--dry-run` first — a rename is indistinguishable from delete + create at the id level.

**For AI agents analyzing data:** before computing any business metric, look up the canonical definition — `agnes catalog --metrics` to find it, `agnes catalog --metrics --show revenue/mrr` to read the SQL and business rules. Use that SQL, adapted to the question. Never invent metric calculations.

## Querying Agnes data — agent rails

When asked about ANY data in Agnes, follow this protocol.

### Discovery first

Before writing ANY query against a table, run:

    agnes catalog --json | jq <filter>     # know what's available
    agnes schema <table>                   # learn columns + types
    agnes describe <table> -n 5            # see real values for shape

NEVER write `SELECT * FROM <table>` blindly. For local-mode tables it's
wasteful; for remote-mode tables it can blow up at 225M rows.

### Choose the right tool

`agnes query` defaults to `--scope auto`: it runs locally when the table is
synced and transparently falls back to server-side execution when there is no
local data or the table is `remote`/`server_only` (a `[scope]` stderr note
says where it ran). `--remote` and `--local` are shorthands for
`--scope server` / `--scope local`. The rails below are the cost-aware manual
choices for LARGE remote tables — auto-fallback runs the query server-side
as-is, so for big BigQuery tables still prefer a filtered snapshot or an
explicit aggregate.

Tables in `agnes catalog` have a `query_mode`:

- **`local`**: data is on the laptop as parquet (synced via `agnes pull`).
  Query directly with `agnes query "SELECT … FROM <table>"`.

- **`remote`** (typically BigQuery): the parquet does NOT exist on the laptop.
  You MUST either:
  1. **`agnes snapshot create`** a filtered subset → query the local snapshot, OR
  2. **`agnes query --remote`** for one-shot server-side execution. Works on
     all `query_mode='remote'` rows regardless of upstream BQ entity type
     (BASE TABLE → Storage Read API with predicate pushdown; VIEW /
     MATERIALIZED_VIEW → BQ jobs API, no pushdown). Cost-guarded by a
     5 GiB scan cap (configurable in /admin/server-config). Direct
     `bq."<dataset>"."<table>"` paths are registry-gated — unregistered
     paths return 403 `bq_path_not_registered`.

- **`server_only=true`** (independent of `query_mode`): materialized/local on
  the server but NOT synced to the laptop (`agnes pull` skips it), so there is
  no local view. Plain `agnes query` still answers — the default `--scope auto`
  finds no local view and re-runs server-side with a `[scope]` note, exactly as
  described above. Only `--local` / `--scope local` fails with "table does not
  exist"; `agnes query --remote` is the explicit form. The catalog surfaces
  this as the `server_only` field and in `fetch_via`.

### `agnes snapshot create` workflow (preferred for remote tables)

    # 1. estimate first
    agnes snapshot create web_sessions_example \
        --select event_date,country_code,session_id \
        --where "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY) 
                 AND country_code = 'CZ'" \
        --estimate
    # → "estimated_scan_bytes: 4.2 GB, result: ~250k rows, 12 MB locally"

    # 2. if reasonable, fetch
    agnes snapshot create web_sessions_example ... --as cz_recent

    # 3. query the local snapshot
    agnes query "SELECT event_date, COUNT(*) FROM cz_recent GROUP BY 1 ORDER BY 1"

### Heuristics for `agnes snapshot create`

- ALWAYS list specific columns in `--select`. Avoid implicit SELECT *.
- ALWAYS include a `--where` for remote tables; otherwise add `--limit`.
- ALWAYS run `--estimate` first when:
  - You're not sure of the data shape
  - The table has `partition_by` or `clustered_by` set (per `agnes schema`)
  - The fetch could plausibly exceed 1 GB local bytes
- Reuse `agnes snapshot list` before fetching — if a snapshot covers your
  query already, skip the fetch.

### BigQuery SQL flavor for `--where`

For `source_type=bigquery` (per `agnes catalog`):

- Date literal: `DATE '2026-01-01'` (NOT `'2026-01-01'::date`)
- Timestamp literal: `TIMESTAMP '2026-01-01 00:00:00 UTC'`
- Now: `CURRENT_DATE()`, `CURRENT_TIMESTAMP()`
- Date arithmetic: `DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)`
- Regex: `REGEXP_CONTAINS(col, r'pattern')` (raw string!)
- NULL: `col IS NOT NULL` (standard)
- Cast: `CAST(x AS INT64)` (NOT `INT`)

For `source_type=keboola` / `source_type=jira` (local), use DuckDB SQL flavor
in your `agnes query` calls — there's no `--where` on local since fetch is implicit.

### Snapshot hygiene

- Reuse snapshots across questions in the same conversation.
- Use descriptive names: `cz_recent`, `orders_q1_us`, `sessions_today`.
- Drop with `agnes snapshot drop <name>` when done with a topic.
- `agnes disk-info` to see total cache size.

### When NOT to use `agnes snapshot create`

- Single aggregate on remote BASE TABLE (`SELECT COUNT(*) FROM remote`):
  use `agnes query --remote "SELECT COUNT(*) FROM web_sessions_example"`.
  Storage Read API pushes the COUNT into BQ — cheap, no materialization.
- Single aggregate on remote VIEW/MATERIALIZED_VIEW: same syntax works
  (#160), but the BQ jobs API can't push WHERE/COUNT into the view body.
  Cost guardrail (default 5 GiB) catches expensive scans → 400
  `remote_scan_too_large` with `agnes snapshot create` suggestion. Pivot to
  `agnes snapshot create <id> --where '<predicate>'` if the cap is hit.
- Throwaway exploration: `agnes query --remote "SELECT … FROM <registered_id>"`.
  Direct `bq."<dataset>"."<table>"` paths are now registry-gated — register
  first or use the catalog id.
- Multi-table JOIN where every table is BigQuery `remote`: run it as ONE
  `agnes query --remote` statement. All BigQuery remote tables in the
  statement are pushed down together as a single BQ job
  (`_bq_remote_execution_plan` wraps them in one `bigquery_query()`), still
  subject to the `remote_scan_too_large` cap — narrow the `WHERE` or pivot to
  `agnes snapshot create` if the cap is hit. A JOIN that crosses engines
  (BigQuery + Databricks) is flatly refused server-side
  (`remote_cross_engine_unsupported`) — there is no push-down or ATTACH
  fallback for it, so `agnes snapshot create` EVERY remote input first (each
  with a filtered `--select`/`--where`, whichever engine it's on — snapshot
  create supports both BigQuery and Databricks `remote` rows), then run the
  JOIN as a plain `agnes query` over the local snapshots. A JOIN mixing one
  remote table with a `local` one: snapshot the remote side, then `agnes
  query` the JOIN locally over the snapshot + the local table.

## Hybrid Queries (BigQuery + Local)

Server-side only. Admins can POST `{sql, register_bq: {alias: bq_sql}}` to `/api/query/hybrid` (see `app/api/query_hybrid.py`), which runs the BQ sub-queries server-side (where BQ credentials live) and joins the result against the server's local parquet views in a single DuckDB session.

There is no analyst-facing CLI flag for this — analysts who need to combine a local table with a remote one should `agnes snapshot create` a filtered subset of the remote table and `agnes query` the join locally, or run the join server-side via `agnes query --remote`.

## Marketplace

Agnes ingests admin-registered Claude Code marketplaces (git repos cloned nightly to `${DATA_DIR}/marketplaces/<slug>/`) and re-serves a single aggregated, RBAC-filtered marketplace back to user instances over two PAT-gated channels: `GET /marketplace.zip` and `GET /marketplace.git/*`. Content is filtered per caller by joining `resource_grants ↔ marketplace_plugins` against the caller's groups.

Full reference — ingestion, the served endpoint, RBAC filtering, user registration inside Claude Code: [`docs/marketplace.md`](docs/marketplace.md). Content-authoring side (`marketplace-metadata.json`): [`docs/curated-marketplace-format.md`](docs/curated-marketplace-format.md).

The unified Library ([`docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md`](docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md) §5.1-§5.2) sits above the marketplace, stack and store: `app/library_model.py::build_library_model` is the single derivation the `/library` page, `GET /api/library*`, and `agnes library list|show|add|remove|upload` all call, so a row's name, owner, sharing and access state can never disagree across surfaces — see [`docs/cli-library.md`](docs/cli-library.md).

## Access control

Two layers, no role hierarchy:

- `user_groups` — named groups. `Admin` (god-mode short-circuit on every authorization check) and `Everyone` (auto-membership) are seeded as `is_system=TRUE`.
- `user_group_members` — `(user_id, group_id, source)`; `source` segregates writers so the sign-in-time Google/Microsoft group sync doesn't clobber admin-added members.
- `resource_grants` — generic `(group, resource_type, resource_id)` triples for any entity-scoped grant.

Gate endpoints with `Depends(require_admin)` (app-level mutations) or `Depends(require_resource_access(ResourceType.X, "{path}"))` (entity-scoped), both from `app.auth.access`. Add a resource type by extending the `ResourceType` `StrEnum` and registering a `ResourceTypeSpec` (with a `list_blocks` projection delegate) in `app/resource_types.py` — no DB migration.

Admin UI: `/admin/access`. CLI: `agnes admin group …` and `agnes admin grant …`. Full reference: [`docs/RBAC.md`](docs/RBAC.md).

A third, optional layer sits above these two and answers a narrower question: not "can this group reach the table", but "what does a caller who can reach it actually see". An admin may attach **one SQL policy** to a registered table — only one that never leaves the server, i.e. `query_mode='remote'` or `server_only=true` — that Agnes substitutes for the table on every server-side read, filtering rows and masking columns by the caller's `$user_email` / `$user_id` / `$user_groups`. Off by default behind `access_policies.enabled`. Full reference: [`docs/table-access-policies.md`](docs/table-access-policies.md).

## Extensibility

### Data Sources (extract.duckdb contract)
New connector = `connectors/<name>/extractor.py` producing `extract.duckdb + data/`. Must create a `_meta` table with columns: `table_name`, `description`, `rows`, `size_bytes`, `extracted_at`, `query_mode`. The orchestrator ATTACHes it automatically.

### Authentication
Auth providers in `app/auth/` (FastAPI-based):
- **Google**: OAuth via Google (Workspace group memberships pulled at sign-in — see [`docs/auth-groups.md`](docs/auth-groups.md) for the GCP setup checklist + the `security` label gotcha)
- **Microsoft**: OAuth via Microsoft Entra ID, single-tenant *enforced* — the reserved `common`/`organizations`/`consumers` endpoints are refused and leave the provider unavailable. Optional Graph group sync (`GET /me/transitiveMemberOf/microsoft.graph.group`, `source='microsoft_sync'`) mirrors Google's, gated off by default (`auth.microsoft.group_sync_enabled`); a tenant is not an identity boundary on its own, so pin `auth.allowed_domain` (see [`docs/auth-microsoft-oauth.md`](docs/auth-microsoft-oauth.md))
- **Email**: magic link (itsdangerous token)
- **Keboola**: OAuth via the Keboola stack (project-bound; optional `X-StorageApi-Token` header auth for existing users, switch-gated)
- **Desktop**: JWT for API

Per-instance offering is narrowed by `auth.providers` (see `config/instance.yaml.example`).

### Web pages

**Before planning any page or UI change, read the pattern catalogue [`web/src/patterns/README.md`](web/src/patterns/README.md)**, then [`.claude/rules/frontend-patterns.md`](.claude/rules/frontend-patterns.md) and [`.claude/rules/frontend-decisions.md`](.claude/rules/frontend-decisions.md). Those rules load on their own only once a file under `web/` is edited, which is after the layout is decided. Hooks (`scripts/dev/ui_review_gate.py`) hold UI work to this: an edit to a UI file is refused until the agent has read the catalogue and the UI playbook (`.claude/skills/agnes-conventions/references/ui.md`), a new shared pattern or status word asks for the person's approval, and a turn whose UI edits on the branch add up to 20 lines or a new file since the last review is held once for `agnes-reviewer-ui`.

UI changes also follow the **UX principles** (`docs/ux-principles/`, indexed in `.claude/rules/ux-principles.md`): user-facing rules such as a quick filter on any list past 6 items, enforced by the shared patterns or a CI guard; add or change one with the `agnes-ux-principles` skill.

**A new page is React** (decision D1): a file route under `web/src/routes/` plus a route record in `web/pages/<page>.json` with `"spa": true, "legacy": false`, served by the shell in `app/web/spa.py`. The route file is data hooks plus exactly one archetype from `web/src/patterns/` (`IndexPage`, `DetailPage`, `FormPage`, `ProseView`, `SettingsOverview`, `SettingsArea`), enforced by `web/src/patterns/archetype-guard.test.ts`. Its slots are filled with the catalogue's patterns; a need no pattern covers is composed in the feature from patterns, or extends the nearest pattern, and a new pattern only comes with the person's approval (`.claude/rules/frontend-patterns.md` → *When nothing fits*); never a one-off component or page CSS. Recipe: [`docs/frontend-spa.md`](docs/frontend-spa.md). These rules win over generic Keboola UI skills that suggest importing `@keboola/design` components straight into a page.

**Pages still on Jinja.** A change to a page with no React head stays in Jinja and does not pull its migration forward ([`docs/frontend-spa.md`](docs/frontend-spa.md) → *Building a new feature while the migration is running*). Those pages use the design-system page shell: `{% extends "base_page.html" %}` (hero + `{% block toolbar %}` + `{% block page %}`) or `{% extends "base_ds.html" %}` (body in `{% block content %}`), **never `base.html`**; the base auto-imports the `ds.*` macros and page CSS goes in `{% block head_extra %}`. `tests/test_design_system_contract.py` rejects `.container:has()` opt-outs, bare `:root{}`, raw `#hex` and `var(--primary)` (use `var(--ds-primary)`). Recipe: [`docs/architecture.md`](docs/architecture.md) → *Extending the Platform → New Web Page*, which now covers Jinja pages only.

**Pages with two heads.** A flipped page keeps its Jinja twin at `/_legacy<path>` until its template is deleted, and a page whose React head is built behind `spa: false` has two already: the `mirror` and `staged` records in `web/pages/` list both kinds with the files they share, and editing one head hands the agent the other.

**Visual standard (binding for Jinja pages and shared CSS; a React page gets its look from the patterns):** `.claude/skills/agnes-conventions/references/design-system.md` — `--ds-*` tokens only, theme switch via `data-theme` (`paper` default since Wave 0, 2026-08 — the issue-#896 prototype look; `blue`/`navy`/`dark`/`auto` remain fully supported and an explicit theme choice always wins), chrome via `data-ui-layout` (hard-wired to `"rail"` — the topnav chrome was retired in the same wave; a configured `instance.ui_layout`/`AGNES_UI_LAYOUT` is tolerated but inert, ignored with a one-time startup warning). A NEW theme value still ships as its own opt-in scoped block, never by mutating an existing theme's block (guarded by `tests/test_ui_layout_theme.py`).

### Hosted Data Apps

Moved to [`.claude/rules/hosted-data-apps.md`](.claude/rules/hosted-data-apps.md); Claude Code loads it when you touch `services/apps_runner/**`, `src/data_apps/**`, `app/api/data_apps*.py`, `app/auth/data_app_viewer.py`, `src/repositories/data_apps*.py`, `cli/commands/data_apps.py`, `app/api/mcp/foundation_tools.py`, `services/scheduler/__main__.py`, `app/api/broker.py`, `src/repositories/data_app_tables*.py`.

### Artifacts

Author-written HTML and JavaScript published at a stable link
(`src/artifacts/`, `app/artifacts/`, `app/api/artifacts*.py`). Before changing
any of it, read [`docs/artifacts.md`](docs/artifacts.md) → *Invariants*: data
settings change only through `ArtifactsService.set_data_settings` (viewer mode
needs an approved author), a version's author is always the account that
publishes it (a clone or import is authored by the target owner and re-reviewed),
and author content reaches no network but its own reader host. `tests/test_artifacts_invariants.py`
fails a repository call that bypasses the service.

## Key Implementation Details

### DuckDB Schema (src/db.py)
- Auto-migrating schema (`v1 → vN`). The current version and migration ladder live in `src/db.py`; per-version schema change notes are in `CHANGELOG.md` — do not maintain a duplicate history here.
- `table_registry`: id, name, source_type, bucket, source_table, query_mode, sync_schedule, etc.
- `sync_state`, `sync_history`: track extraction progress.
- `users`, `audit_log`: account state + audit trail. RBAC lives in `user_groups` + `user_group_members` + `resource_grants`.
- System DB at `{DATA_DIR}/state/system.duckdb`, analytics DB at `{DATA_DIR}/analytics/server.duckdb`.

### SyncOrchestrator (src/orchestrator.py)
- `rebuild()`: scans extracts dir, ATTACHes all, creates master views, updates sync_state.
- `rebuild_source(name)`: single source (used after Jira webhooks).
- Thread-safe via `_rebuild_lock`.

### Connector Pattern
- **Keboola**: `connectors/keboola/extractor.py` uses the DuckDB Keboola extension, falls back to `client.py` (legacy Storage API wrapper).
- **BigQuery**: `connectors/bigquery/extractor.py` uses the DuckDB BQ extension (remote-only, no download).
- **Jira**: `app/api/jira_webhooks.py` → `connectors/jira/service.py` → `incremental_transform.py` → `extract_init.py` updates `_meta`.
- **Databricks**: `connectors/databricks/extractor.py` materializes registered SQL on a SQL warehouse (Statement Execution API → Arrow → parquet, no SDK); `remote.py` ships an analyst's statement to the warehouse per query for `query_mode='remote'` rows; `attach.py` + `extract_init.py` optionally ATTACH Unity Catalog into DuckDB (`uc_catalog`/`delta`, opt-in, experimental) so remote rows can be JOINed locally; `semantic_layer.py` mirrors Unity Catalog metric views into `metric_definitions` (`source='databricks_semantic_layer'`, scoped prune per workspace).

### LLM cost accounting (`src/llm_pricing.py`)

Moved to [`.claude/rules/llm-cost-accounting.md`](.claude/rules/llm-cost-accounting.md); Claude Code loads it when you touch `src/llm_pricing.py`, `src/observability/**`, `app/chat/**`, `src/chat_cost.py`, `app/services/usage_stats.py`, `app/api/admin_sessions.py`, `app/api/broker.py`, `app/api/admin_usage.py`, `app/api/broker_agent_policy.py`, `src/repositories/llm_calls*.py`, `app/api/admin_session_analysis.py`, `src/conversation_export.py`, `src/repositories/graph_ingest_runs_pg.py`.

### Config Loading
1. `config/loader.py` loads `instance.yaml`.
2. `app/instance_config.py` exposes `get_data_source_type()`, `get_value()`.
3. Table config lives in DuckDB `table_registry` (not markdown files).

### Files NOT to modify (stable infrastructure)
- `connectors/jira/file_lock.py` — advisory file locking

(`services/ws_gateway/` was previously listed here but the standalone
service no longer exists: wave-2F task 6 absorbed its WS + auth + heartbeat
logic into `app/api/notifications_ws.py` (gated to `Role.GATEWAY` processes)
and its dispatch path into `app/notifications.py::publish_notification`,
which rides the coordination pub/sub channel `notify:{user}` instead of the
old in-memory `connections` dict + Unix-socket HTTP dispatch.

`connectors/jira/transform.py` was previously listed here but has been
removed: the `_remote_links` hardening in 0.54.19 required modifying
`transform_remote_links` and `transform_all` to honor a new "overlay
absent → preserve existing rows" contract. The transform module remains
sensitive — touch it only when you understand the JSON-overlay /
parquet-rewrite pipeline end-to-end — but it is no longer off-limits.)

## Release process

Full recipe, deploy workflows, manual rollback runbook, weekly tag-housekeeping, and CI quirks: [`docs/RELEASING.md`](docs/RELEASING.md). The non-negotiable rules:

- **Changelog discipline.** Every PR that changes user-visible behavior MUST add a CHANGELOG **fragment** in the same PR: one file `changelog.d/<slug>.md` holding `### Added|Changed|Fixed|Removed|Internal` headings and bullets, `**BREAKING**` prefix for breaking changes (format: `changelog.d/README.md`). No follow-ups. Never write the bullet into `CHANGELOG.md` itself — its `## [Unreleased]` is assembled by the daily cut, which folds every fragment in, renames the section and deletes the files; every PR used to edit that one section and it conflicted on every `main` sync (#2295). `tests/test_changelog_integrity.py` validates each fragment and rejects an inline bullet with the fix. **Released `## [X.Y.Z]` blocks are frozen** — they are the record of what shipped, and a merge that lands your `[Unreleased]` bullet inside one (the common failure mode when a long-lived branch merges `main`) is a defect, not a formatting nit. `pyproject.toml`'s `[tool.agnes] released_changelog_sha256` pins a SHA-256 of the whole released region and `tests/test_changelog_integrity.py` fails on a mismatch. Fix `CHANGELOG.md`, not the checksum — `scripts/release_cut.py --rebaseline` re-stamps it and is for a deliberate, reviewed edit to shipped notes, never for clearing a red guard.
- **Release-cut is a dedicated cut PR, never a feature PR.** A feature/fix PR only ever adds a `changelog.d/` fragment — it never edits `CHANGELOG.md`, bumps `pyproject.toml`/`server.json`, or renames `[Unreleased]`. `.github/workflows/daily-cut.yml` cuts on demand, dispatched with the exact calendar version `YYYY.W.P` (the ISO year and week of the cut's date in Europe/Prague, then the cut number in that week from 0; no schedule and no minor/patch bump — the fleet's `agnes-release` skill dispatches it), into a PR labeled `release-cut` — this is what killed the old CHANGELOG-rename race between competing feature PRs. It cuts one at a time but not forever: an open cut older than three days is closed by the next run and re-cut on current `main`, because a bot-authored PR can never clear `main`'s approval rule on its own and one unnoticed cut used to freeze every following one (#2330). The cut PR is queued by a person rather than by armed auto-merge (a standing merge instruction a force-push would inherit), and `tag-release.yml` now fires itself when a version bump lands on `main` (its `detect` job proves the version actually changed, so an unrelated `pyproject.toml` edit is a no-op) — tagging `vX.Y.Z`, dispatching `release.yml` on that tag (which builds and smoke-tests `:vX.Y.Z` from the tag's commit and moves no channel tag), creating the GitHub Release and publishing `server.json` to the MCP registry without a dispatch. The approval is automated too, by `release-cut-approve.yml`: it approves only a PR whose CONTENT `scripts/ci/verify_release_cut.py` confirms is a cut (the version moves up and nothing else differs), pins the approval to that commit and withdraws it if the head moves, and starts the cut's `pull_request` CI run, which GitHub parks unstarted for a bot-opened PR — using the `devin-bridge` environment's `RELEASE_CUT_APPROVE_TOKEN`, since GitHub refuses to let an account approve its own PR. Queueing the cut is always a person's step (`gh pr merge <N> --merge`); **without that secret the workflow does nothing and the person also approves the cut and starts its CI** — the setup is four steps in the doc below. Manual `gh workflow run tag-release.yml -f tag=vX.Y.Z` remains the repair path. See [`docs/RELEASING.md`](docs/RELEASING.md) → *What is automatic, and the one step that is not*.
- **The CLI version is stamped by the build, not by the cut.** `release.yml` appends the CalVer build id it already claims to `pyproject.toml`'s version as a PEP 440 local segment before `uv build` (`scripts/ci/stamp_build_version.py` → Dockerfile `AGNES_BUILD_ID`), so the wheel at `/cli/latest` is `0.101.0+2026.09.124` and is strictly newer on every push to `main`. This matters because `agnes self-upgrade` is a silent no-op unless the server's version is strictly newer: while the version waited on an unapproved cut, every analyst's `agnes update` did nothing for nine days. A late cut is now only a documentation delay. Every workflow that publishes an image stamps, and all of them derive `N` from ONE source, the Actions run id — a channel-dependent magnitude would make a CLI installed from one channel outrank every later build of another and stop upgrading, and the commit timestamp (the first attempt) is author-controlled and provably non-monotonic in this repo's own history. `AGNES_BUILD_ID` stays empty by default so a plain local `docker build` does not stamp. Ordering guarantees are asserted in `tests/test_stamp_build_version.py`; full rationale in [`docs/RELEASING.md`](docs/RELEASING.md) → *The build stamps its own version*.
- **Before a push, run the smoke lane** — `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q` (one to two minutes), plus `--lane impacted` or the test files you changed by path when you want the tests your diff touches. CI runs the smoke set and the impacted lane on the PR, a stratified ~30% sample of the touched areas there when the diff is too broad to target (never the full suite; the `full-ci` label is the explicit opt-in to it), and the full suite in the merge queue; running a broad suite locally as well is the single biggest cost in the merge cycle and buys nothing CI is not about to compute. The root `conftest.py` enforces this: outside CI, the fast lane, the whole suite, or an impacted lane that cannot target the diff stops before collection unless `--broad-local` is passed, which is for reproducing a CI failure a narrower run will not show. `connectors/` is not optional in the smoke or impacted lane: every connector keeps its tests beside the code, so `tests/` alone skips them. Failures in code you touched: fix before pushing. Failures unrelated to your diff: confirm they reproduce on a clean branch (a detached worktree at `origin/main` — never a bare `git stash`, the stash stack is shared across worktrees), note them in the PR body, don't block on them. Before blaming the diff at all, check the venv is activated: a lane run with `.venv/bin/pytest` but no venv on `PATH` fails a whole file for environment reasons alone. A merge-magnet change (`src/db.py`, `tests/conftest.py`, `app/main.py`) gets a sample of every area from CI on the PR without asking; locally run the smoke lane and the tests that name what you changed.
- **Watch the post-merge `release.yml` run.** On `main` pushes a `smoke-test` job pulls the just-built `:stable` image and runs a docker-compose stack; if it fails, the `rollback-on-smoke-fail` job calls the reusable `rollback.yml` workflow which re-points `:stable` and `:rapid` (the rapid delivery channel; `:daily` is promoted separately by `promote-daily.yml`) to the previous known-good build and opens a tracking issue labeled `bug`. Success signal after merge = `smoke-test` green + `rollback-on-smoke-fail` skipped. If the rollback fires, the merge shipped a broken image to GHCR — investigate the tracking issue before any further push (the issue body has the failing image, commit SHA, deprecated tag, and rollback target). Manual rollback / forced target / weekly tag-pruning operator commands are in [`docs/RELEASING.md`](docs/RELEASING.md).

## Specialized agents, skills & commands

Agnes ships a Claude Code dev-agent kit under `.claude/` (auto-discovered). Pick
the right tool:

| Need | Use | How |
|---|---|---|
| Chart a large, foggy effort — destination known, too many decisions open to write a plan | `agnes-wayfinder` | a map + numbered decision tickets as markdown under `docs/superpowers/maps/<effort>/`; resolve one per session (`research` excepted) until the route is clear, then hand off to `superpowers:writing-plans` → `/agnes-build`. Explicit invocation only; if you can already state the steps, skip it. |
| Verify a change before claiming it's done | `verify-agnes-change` | cheapest-first loop: `scripts/verify_syncmap.py` (instant, the sync-map rows no test guards) → the guards your diff touches → `--lane smoke` → `/agnes-review`. Broader suites are CI's job: the smoke set and the impacted lane (or a stratified sample) on the PR, the full suite in the merge queue. Fix and re-run each gate until it passes. |
| Prove a change works in the running app, or reproduce a user report | `verify-agnes-app` | launches a disposable local Agnes from an empty data dir, drives the feature through the browser pane, the CLI and the REST API as its feature map describes, and keeps the evidence after cleanup. `maintain-verify-agnes-app` (explicit invocation only) keeps that feature map honest as the app changes. |
| Bring the macOS desktop app up to date with what the web gained | `macos-desktop-parity` | pins a target, runs `python3 scripts/dev/desktop_parity.py check` (every web change since `clients/macos/parity.json`'s checkpoint, plus every open gap), triages it read-only, ships the desktop changes with live evidence from the native app, and advances the checkpoint to the target. Explicit invocation only. |
| Decide whether a change needs a test, write the few that do, or fix a bug | `agnes-test-writing` | is the feature covered, is the change a named exception; basic coverage for a new feature (a handful of tests); extend the owning test; the kinds never written and the speed rules (`wait_until`, `shared_app`). |
| Delete or merge a test, or clean up after a change that made one meaningless | `agnes-test-pruning` | the reasons a test goes, the evidence each needs, what stays protected. |
| Cut down the tests of one area | `agnes-test-review` | measure the area, map tests to features, delete, merge and speed up, then one PR with a before/after report. Explicit invocation only. |
| Review a change before merge | `/agnes-review` | scope-gated review **team** (rules always fires; adversarial is opt-in via `--adversarial`; architecture / rbac / parity / ui fire only in-scope) + `agnes-review-consolidator` → one advisory report (`file:line` + severity, ≤15 findings). Read-only working tree; optional comment-only PR post. |
| Implement a whole plan in parallel | `/agnes-build` | decomposes a plan into independent tasks (sync-map coupling), builds each in its own git worktree via `agnes-builder`, integrates (migration serialized last), then runs `/agnes-review`. |
| Implement a feature (connector / endpoint / web page / repo method / migration) | `agnes-builder` | disciplined implementer (no new test outside the named exceptions, DuckDB↔PG parity in the same change, migration-ladder sync, CHANGELOG, no customer-specific content in shipped files, scope discipline). Routes to the `agnes-conventions` playbooks. |
| Cut a release / tag | `agnes-releaser` | per the release process. |
| Find out why nothing is merging / chase idle PRs | `stale-pr-sweep` | `python3 scripts/dev/stale_pr_sweep.py` classifies every PR idle >24 h with the `pr-next-step` classifier, comments the author with the one unblocking step (`--post`), and lists what only a person can clear. |
| Babysit your own PRs through the merge queue: notice an ejection, learn why, act | `merge-queue-babysit` | `python3 scripts/ci/mq_triage.py own` lists your PRs in or ejected from the queue; `triage <N>` classifies the latest ejection (`own_defect`, `caused_by_ahead`, `infra_crash`, `queue_conflict`, `flaky_single`, `unknown`) and prints the next step. The CI monitor does not see merge-queue ejections. Acts on your own PRs only and never notifies anyone else. |
| Decide whether to wait, act or escalate on your own PR (CI, Devin, approval, queue) | `pr-next-step` | `python3 scripts/dev/pr_next_step.py <N>` reads the PR's signals and prints WAIT (with a deadline), ACT or ESCALATE and the exact next step. A `PostToolUse` hook runs it after `git push` and `gh pr create|ready|merge`; on WAIT, run it with `--watch` in the background. |
| Name, rename or redefine a user-visible concept | `agnes-domain-language` | challenge the term against `GLOSSARY.md`, test it with edge-case scenarios, update the glossary in the same PR; ADR in `docs/adr/` only for hard-to-reverse, surprising trade-offs. |
| Regression-test a release candidate deployed on a test instance | `agnes-rc-regression` | scope from the diff since the last tag → seed via `tests/remote` → charter agents C1–C8 + ISTQB wave → 2-repro findings → regression triage against a baseline instance on the previous release (code comparison as the fallback) → bilingual report → an informational comment on the cut PR (never blocks the release). Every confirmed finding becomes a `tests/remote` test. Explicit invocation only. |
| Deep knowledge while editing a subsystem | `agnes-*` knowledge skills | auto-loaded by description. |

**Agents** (`.claude/agents/`): `agnes-reviewer-rules`, `agnes-reviewer-adversarial`,
`agnes-reviewer-architecture`, `agnes-reviewer-rbac`, `agnes-reviewer-parity`,
`agnes-reviewer-ui` (UI consistency, on `web/src/`, `app/web/templates/`,
`app/web/static/`: run before a turn with a real UI change ends, and in `/agnes-review`) + `agnes-review-consolidator` (the review team), `agnes-builder` (implementer),
`agnes-decomposer` + `agnes-integrator` (the build team),
`agnes-releaser` (release), `agnes-e2e-tester` (E2E/smoke verification).

**Commands** (`.claude/commands/`): `/agnes-review`, `/agnes-build`.

**Skills** (`.claude/skills/`): knowledge — `agnes-orchestrator`, `agnes-rbac`,
`agnes-connectors`, `agnes-release-process`; implementation playbooks —
`agnes-conventions` (`SKILL.md` + `references/{connector,repo-parity,migration,endpoint-rbac,web-page,ui}.md`);
verification — `verify-agnes-change` (the pre-merge loop), `verify-agnes-app`
(drive the running app and keep the evidence) and `maintain-verify-agnes-app`
(keep its feature map current, explicit invocation only); testing —
`agnes-test-writing` (whether a change needs a test, and the few that do),
`agnes-test-pruning` (deleting with evidence) and `agnes-test-review` (cutting
an area's tests down, explicit invocation only); planning —
`agnes-wayfinder` (the pre-plan map, for efforts too foggy to plan yet);
triage — `agnes-feedback-triage` (turning a channel of user reports into
tracked work; verify against `main` before filing anything),
`agnes-backlog` (one sentence to a deduplicated, swept issue; files it once
the drafts pass the lint and a last duplicate check, without waiting for
approval, or only prints the plan on a dry run) and
`stale-pr-sweep` (why each idle PR is stuck, and who has to act) and
`merge-queue-babysit` (why the merge queue ejected one of your PRs, and the
one action that allows);
language — `agnes-domain-language` (keeping `GLOSSARY.md` and `docs/adr/` current);
test environments — `sharepoint-test-tenant` (explicit-only: stand up an isolated
Microsoft 365 trial tenant, its Graph apps and a filled document corpus for the
SharePoint connector).
Read the relevant one before editing that part of the codebase.

**Invariants & guards:** the change-safety **sync-map** lives in `CONTRIBUTING.md`
(walked by the review team — surfaces that must change together, incl. DuckDB↔PG
parity and REST×CLI×MCP coverage). A PostToolUse **quality hook**
(`scripts/post-edit-quality.sh`, wired in `.claude/settings.json`) runs ruff
fix/format + mypy on every edited Python file.

Design rationale: `docs/superpowers/specs/2026-05-15-agnes-agents-design.md`,
`docs/superpowers/specs/2026-06-05-agnes-dev-agent-kit-design.md`.

## Codex and other agents

Codex reads this file through `AGENTS.md`, a symlink to it; other tools that
read `AGENTS.md` get the same text. The Claude Code kit above is the source of
truth, and `scripts/dev/sync_codex_kit.py` derives the Codex layer from it:
`.agents/skills/` (every skill, plus `agnes-review` and `agnes-build` as
explicit-only skills) and `.codex/agents/` (every agent, by the same name).
`tests/test_codex_kit.py` fails when that layer is stale. `.codex/config.toml`
and `.codex/hooks.json` are hand-maintained; the hooks dispatch to
`scripts/codex_hook.py`, which runs `post-edit-quality.sh` after an edit and
adds `.claude/rules/` text before one. Setup, trust and known gaps:
[`docs/codex-development.md`](docs/codex-development.md).

Where the kit names a Claude Code tool, use the Codex equivalent:

| Claude Code | Codex |
|---|---|
| the `Skill` tool, `/agnes-review`, `/agnes-build` | a `$skill` mention: `$agnes-review`, `$agnes-build` |
| `Task`, `TeamCreate`, a named agent | spawn the Codex subagent of the same name |
| `ccd_pr` (the desktop app's CI monitor) | `gh pr checks <N>` and `gh api 'repos/{owner}/{repo}/pulls/<N>/reviews'` |
| `CLAUDE.local.md` | nothing; it is a personal Claude Code file |

## Project conventions

### Security invariants (untrusted input)
Any code touching untrusted input — HTTP requests, uploaded files, a connector's
`extract.duckdb`, a curated-marketplace repo, Slack/Telegram messages, or URLs —
must follow the security playbook: `.claude/skills/agnes-conventions/references/security.md`.
Read it before writing or reviewing such code. The non-negotiables, each a real
prior finding: escape SQL identifiers (`quote_ident`, never bare `f'"{name}"'`);
no file paths in `FROM`/`JOIN` on `/api/query`; sanitize before `innerHTML`
(`window.AgnesMarkdown.render` in `app/web/static/js/components/markdown_safe.js`
is the ONE markdown→HTML sanitizer in the web app — chat's `renderMarkdownSafe`
and the builders' rows both go through it; never raw `marked.parse`, never a
second sanitizer copy); render authored templates with
Jinja2 `SandboxedEnvironment`; keep regexes over untrusted text linear-time;
validate **and** realpath-contain filesystem paths built from untrusted names;
never put secrets on argv or in URL query strings (git credential helper +
hidden prompts + `Authorization: Bearer`); gate credential egress with a host
allowlist (`is_attach_host_allowed`); derive client IP from trusted proxy hops
(`app.auth.client_ip.trusted_client_ip`), never leftmost XFF; require a CSRF
token on state-changing web POSTs and never mutate on GET; scope infra exposure
per-instance, never fleet-wide. `agnes-reviewer-rules` runs the reviewer
quick-scan from that playbook on every PR. Every audit action string must be
registered in `src/audit_events.py`'s `CATALOG` (or covered by
`DYNAMIC_ACTION_PREFIXES`), and new audit writes go through `log_safe`. Every
mutating, read (`GET`), and WebSocket route must declare its audit posture in
`src/audit_posture.py` — a cataloged action or an exempt reason from the
closed vocabulary, never left undeclared — enforced by
`tests/test_audit_catalog.py`, `tests/test_audit_route_posture.py`, and
`tests/test_audit_read_posture.py`.

### Customer-specific content stays out of what ships
The GitHub repository is private, so docs, PRs, commits and planning material may name Keboola's own private repositories (`keboola/agnes-fleet`, the infra repos) and Linear issues. What still matters is what ships: the Docker image is built from this repo and runs on every customer's instance, and the code is licensed source-available (PolyForm Small Business). Everything `.dockerignore` does not exclude reaches every customer — code, comments, config defaults, templates, and root-level files such as `README.md`, `CLAUDE.md` and `CHANGELOG.md` (and therefore every `changelog.d/` fragment). **Nothing that identifies one customer belongs there**: no customer or deployment names or brands, cloud project IDs, internal hostnames, service-account emails, instance slugs, or secrets. Frame motivations abstractly ("behind a TLS-terminating reverse proxy") and use placeholders (`example.com`, `<your-host>`, `<instance>`). `docs/`, `dev_docs/`, `.claude/`, `infra/`, `tests/` and `.github/` are excluded from the image: they may name internal systems and private repositories, but a specific customer instance is still written `<instance>` and no secret ever appears. Customer-specific automation lives in the private infra repos that *consume* this repo. Before opening a PR, scan the diff of shipped files for customer-specific tokens.

### Cloud-agnostic by default — on-prem parity

Agnes runs on the Keboola-operated GCP fleet **and** on infrastructure a
customer owns, with no dependency on any Agnes-operator cloud account
([`docs/on-prem-deployment.md`](docs/on-prem-deployment.md)). Both are the same
image built from the same code, and a feature must work the same way in both.

**A new dependency on a cloud provider's own service needs explicit approval
before it is written** — Secret Manager, GCS/S3/Blob through a native SDK,
Pub/Sub or another managed queue, Cloud Logging/Monitoring, KMS, Vertex AI or
Bedrock as the only model path, the GCE/EC2 metadata server, a managed
identity, or any `google.cloud.*`/`boto3`/`azure.*` import outside a data
connector. Stop and ask; do not design around the question. The approved PR
says, in its description, which of these holds:

1. **Same code path everywhere (the default and the preferred answer).** The
   feature uses a portable seam that on-prem already has: app-state in
   Postgres, settings in the `instance.yaml` overlay, secrets in the vault
   (see *New configuration values and secrets* below), object storage through
   `src/object_store.py` (S3-compatible, which covers GCS interop, SeaweedFS
   and MinIO — never a native GCS or AWS client), coordination through
   `app/coordination/`, LLM calls through the provider-agnostic
   `connectors/llm/` client. Cloud and on-prem differ only in configuration.
2. **An on-prem alternative behind the same interface.** When no seam fits,
   add one: an interface with a portable implementation that on-prem runs and
   the cloud one as a second implementation chosen by configuration. The
   feature's own code never branches on "are we in the cloud".
3. **Not available on-prem, deliberately.** The feature is off when its
   dependency is absent, says so in the UI/API (never an unhandled 500), and
   `docs/on-prem-deployment.md` names it in *Appendix B — Deliberate
   omissions*.

Any new outbound network destination also gets a row in that document's
*Appendix A — What leaves your network*. Not a platform dependency: a data
source the customer chooses to connect (BigQuery, Snowflake, Databricks,
Keboola) — its SDK lives in `connectors/<name>/` — and the Terraform module
under `infra/`, which is the managed-cloud path by definition.

### No comments in code

Code explains itself: clear names, small well-named functions, explicit
structure. **Added or changed lines carry no comments** — no explanatory
`#`/`//` lines, no section banners, no `TODO`/`FIXME`, no commented-out code,
no docstring that restates the signature. What would have gone in a comment —
the why, the measurement, the rejected alternative, the follow-up — goes in the
PR description (and the linked issue), where the reviewer reads it.

This applies to every language in the repo — Python, TypeScript, shell, SQL,
Dockerfiles, workflow YAML, Terraform — and to tests. It overrides "match the
surrounding style": much existing code is heavily commented, and a new change
does not continue that. Existing comments are not removed wholesale; a comment
your change makes wrong is deleted, not rewritten.

Not comments in this sense, and still allowed:

- text the program consumes at runtime — a FastAPI route or model docstring
  (it becomes the OpenAPI description), an MCP tool docstring (the agent-facing
  tool description, see `command-ux.md`), a Typer/Click command docstring (the
  `--help` text);
- tool directives — `# noqa: <code>`, `# type: ignore[<code>]`,
  `# pragma: no cover`, `# nosec`, `// eslint-disable-next-line <rule>`,
  `@ts-expect-error`, a shebang, an SPDX licence header.

### Tests are the exception, not the default

Most tests agents wrote here broke for reasons that were not bugs — copy,
markup, a refactor, a hardcoded list — while the failures that caught real
defects came from whole-surface checks. Evidence and the cleanup:
[`docs/superpowers/specs/2026-10-08-test-diet-design.md`](docs/superpowers/specs/2026-10-08-test-diet-design.md).

**Default: no new test.** A change is verified by running it: the existing
tests the impacted lane selects, the app, the CLI, the smoke run. To run the
app the way a user does and keep the evidence, use the `verify-agnes-app`
skill.

**A new or uncovered feature gets basic coverage:** its main use case, one
refusal and one boundary — a handful of tests at whatever level is cheapest
to make real (an end-to-end call through the API, the CLI or the page counts),
never one per line, field or variant.

**Beyond that, a new test is allowed only for:**

1. a bug that was actually found, as one test that replays it;
2. a security or adversarial property;
3. non-obvious logic that running the product does not exercise — a parser,
   SQL validation or rewriting, a connector's data transform, a migration,
   concurrency or atomicity;
4. a contract case for an existing frozen DuckDB↔PG pair;
5. a whole-surface sweep or guard that replaces many tests.

Extending an existing test is preferred over adding a file. The PR
description names the exception each new test uses.

**Never written, whatever the exception:**

- assertions on copy, markup, `id`/`class` or CSS;
- tests that read template or JS source text;
- JS run under `node` from a source slice;
- wall-clock timing assertions;
- tests of hardcoded lists or counts;
- existence-only tests;
- mocks of the repository's own code;
- one test per field or variant;
- docstrings narrating a test's history.

**A test that fails because of an intended change** is updated when the use
case it protects still holds and only its expected outcome changed, and
deleted when it pinned an incidental detail (copy, markup, a list, the shape of
the implementation); never add a second test beside it. Protected tests are
never deleted: security and invariant tests, the guards named in
`CONTRIBUTING.md`, this file and `REVIEW.md`, the `tests/db_pg` contract,
migration and schema tests, `tests/remote`, `tests/e2e`, and the whole-surface
sweeps. For those, the code or the test is fixed.

**CI refuses the kinds it can detect; review covers the rest.** No CI check
counts test lines or caps how many tests a PR adds.
`tests/test_test_value_ratchet.py` refuses a new test that asserts nothing,
copies or nearly copies another test of the same file, reads one source file
and asserts a string in it, waits with a fixed sleep, starts a process, or
builds its own app. Existing cases are frozen per file in
`tests/test_value_ratchet_frozen.json` and the counts only go down. Reviewers
(Devin through `REVIEW.md`, the `/agnes-review` team) point out the rest as a
recommendation, and the PR description names the exception each new test uses.

**TDD applies only to a test this rule allows:** write it first and watch it
fail. This overrides the superpowers `test-driven-development` skill and the
TDD steps in `writing-plans`, `executing-plans` and
`subagent-driven-development`; a plan contains no test task outside the cases
above. How to apply the rule: `agnes-test-writing`; how to delete a test with
evidence: `agnes-test-pruning`.

### New features ship behind a rollout switch

**A feature** is a change that a user, an admin or an agent can newly see or
use, or that changes how an existing capability behaves for them: a page or
route, an API endpoint, a CLI command, an MCP tool, agent behaviour, an
integration or new outbound destination, a background job with a user-visible
effect, a changed behaviour of an existing feature. **Not a feature**, no
switch needed: a bug fix that restores intended behaviour, a security fix, a
copy or text change, a refactor, internal tooling, CI, tests, dev skills and
agents, documentation, a performance change without a behaviour change. When
in doubt, it is a feature.

**The rule.** Every new feature ships behind a rollout switch: a `Switch` in
`app/switches.py` with `purpose="rollout"`, `default=False`, the feature's
GitHub `issue` and the `introduced` date, read with `switch_value(...)` so the
code path is unreachable while it is off. One switch gates one feature; a
feature split over several PRs reuses its switch. The three purposes are
`rollout` (temporary, gates a feature through its lifecycle), `kill` (a
permanent emergency off switch for a shipped capability, default on) and
`config` (a permanent per-instance setting, not part of a rollout).

**Lifecycle.** *New*: the switch exists with `default=False` and the feature
is off on every instance until its admin turns it on in
`/admin/server-config`. *Done*: the feature has run switched on across every
instance of the managed fleet for 14 days with no regression attributed to it;
a PR then flips the default to on, records `default_on_since` and states the
evidence (which instances, since when, no open regression) in its description.
*Removed*: within 30 days after `default_on_since` a PR deletes the switch and
its switch-off code path, or deliberately reclassifies it as a `kill` switch
with a one-line reason. A rollout switch past that window is overdue and is
reported by the weekly lifecycle job.

**Decided at the start.** When work on an issue begins, before planning,
decide whether it is a feature and which rollout switch gates it (an existing
one or a new one); when that is unclear, ask the person first. A Feature issue
names its switch in a `## Feature switch` section
(`.claude/skills/agnes-backlog/`). The full lifecycle and the fields are in
[`docs/feature-flags.md`](docs/feature-flags.md) → "Lifecycle of a feature
switch". A `UserPromptSubmit` hook
(`scripts/dev/feature_switch_prompt_hook.py`) reminds the agent when a prompt
mentions an issue or a feature.

### Existing code is not precedent

Agents extend what they see, so one workaround in the codebase becomes the
pattern the next ten changes copy. Much of the existing code predates the
rules in this file: heavily commented modules, the
`os.environ.get(X) or get_value(...)` override pair, `app/support_config.py`
reading its settings from the environment, the frozen DuckDB app-state
repositories, `base.html`. A neighbour that breaks a rule is the thing to
migrate, not the pattern to copy — "the file next to it does the same" is
never the justification for a new instance. Before extending a pattern, check
it against the rules here and the paved paths in
[`REVIEW.md`](REVIEW.md#4-paved-paths); when they disagree, the rule wins.
Migrating the old code is not part of your change unless it is small and in
the file you already touch; otherwise record it in the PR description.

### A repeated mistake is fixed in structure, not in prose

When the same kind of mistake is corrected a second time — by a reviewer,
Devin, CI or a person — the fix is not another paragraph in this file. In
order of preference:

1. **Make it impossible.** A type, a single entry point, a module boundary:
   the `*_repo()` factory, the typed `RequiresPostgresBackend`, the one
   markdown sanitizer. Code that cannot express the mistake needs no rule.
2. **Make CI fail on it.** Preferably a check in `scripts/verify_syncmap.py`
   over the diff's added lines, or a whole-surface sweep over the running app
   or a registry — not a pytest guard that reads template, JS or Python source
   text, which proves only that a string is present. When existing code
   already violates it, a ratchet freezes the existing cases and refuses new
   ones (`tests/test_repository_registry_pg_first_ratchet.py`,
   `scripts/list_untyped_api_routes.py`).
3. **Only then write a rule** — here, in [`REVIEW.md`](REVIEW.md) and in the
   `CONTRIBUTING.md` sync-map, with `none — review only` in its *CI guard?*
   column so the missing guard stays visible.

A rule without a guard is debt: it holds only while every agent reads it and
every reviewer remembers it.

### Command & search UX standard
Every user-facing read/find surface (CLI command, MCP tool, web search box)
follows one model: **default scope = auto/everywhere, result origin always
labeled, `--scope auto|local|server` as the only override** (legacy `--remote`/
`--local` are frozen aliases — never add a new boolean scope flag or flip an
existing default). Flag vocabulary for new commands: positional search term,
`--limit`, `--json`. "Not found" errors must hint the next step (shared helper:
`cli/query_hints.py`). Server-side MCP foundation tools are defined once in
`app/api/mcp/foundation_tools.py` (guarded by `tests/test_mcp_tool_parity.py`).
Full playbook + review checklist: `.claude/skills/agnes-conventions/references/command-ux.md`
(sync-map rows in `CONTRIBUTING.md` make this a blocking review finding).

### Domain language — `GLOSSARY.md`
`GLOSSARY.md` is the one list of what Agnes's domain words mean, grouped by
area. Read it before naming anything a user, admin or API caller will see — a
payload field, CLI verb, MCP tool, UI label, config key, doc heading — and use
its terms, never a word from an _Avoid_ list. **A change that introduces,
renames or redefines such a term updates `GLOSSARY.md` in the same PR**, via the
`agnes-domain-language` skill. Two rules shape every entry: prefer the wider
industry's word over a coinage, and never let one area claim a generic word
(**Claim Extraction**, not "extraction"). When code contradicts a definition,
the definition stays and the code is fixed or an issue filed — the glossary
holds no implementation detail. Decision records for hard-to-reverse naming or
design choices live in `docs/adr/`.

### Issue economy — fix or close, don't spawn
The default reaction to "I noticed something while doing X" is **fix it now**, **close it as moot after audit**, or **record the follow-up in the PR description** — not "file an issue". Before filing any follow-up issue: verify the claim is still true on current `main` (issues routinely cite moved line numbers and deleted call sites — if the premise is gone, close the parent), and check whether it's a ≤30-min, ≤1-file fix you could just do in the current PR. Filing is acceptable only for multi-file refactors with open design questions, production changes needing operator coordination, unclear cross-team ownership, or bugs whose fix would balloon the current PR ≥3×. When investigating an existing issue, reproduce the symptom on current `main` first; if it doesn't fire, close with a comment documenting the audit. When in doubt: fix it, or close it. When filing is justified, search the backlog first (open issues, issues closed in the last 180 days, open PRs) and file through the `agnes-backlog` skill, which does that search, the sibling sweep and the draft.

### Dual-backend discipline — PG-first ratchet (A3)

Postgres is the canonical, only-growing app-state backend. **The DuckDB
app-state backend is frozen (A3, remediation-program Track A):** the ~65
existing DuckDB↔PG repo pairs and the `src/db.py` migration ladder stay
maintained (bugfixes, contract tests, method parity) until they are deleted
outright by a later cleanup pass, but **no new DuckDB app-state surface may
be added** — no new `src/repositories/<name>.py` DuckDB repo module, no new
`_REGISTRY` entry with a DuckDB backend, no new `src/db.py` `_vN_to_v(N+1)`
schema step. (This freeze is scoped to *app-state* only — analytics DuckDB,
the `extract.duckdb` contract, `analytics.duckdb`, and DuckDB extensions
like BQ/FTS are untouched and stay DuckDB-only by design.)

**New app-state work is Postgres-only:**

- **New repository = `src/repositories/<name>_pg.py` only**, no DuckDB
  sibling. Register it in `src/repositories/__init__.py` `_REGISTRY` with
  only the `PG` backend. Reach it through the `*_repo()` factory, never
  instantiate directly — same rule as always.
- **New schema change = an Alembic revision only** (`migrations/versions/`),
  no matching `_vN_to_v(N+1)` step in `src/db.py`. `src/db_pg.py`
  (`Base.metadata`) still needs the SQLAlchemy model, as always.
- **A PG-only feature must fail clean, never with an unhandled 500, on an
  instance still running the frozen DuckDB app-state backend.** Resolving a
  PG-only repo key while the active backend is DuckDB raises the typed
  `src.repositories.RequiresPostgresBackend` (naming the feature); the
  app-wide handler in `app/main.py` translates it to a `501`. See
  `docs/migrations.md` → "Adding a PG-only feature" for the full recipe.
- The static ratchet is `tests/test_repository_registry.py::test_registry_backends_are_symmetric`
  (a `_REGISTRY` entry may carry every backend — a frozen pre-A3 pair — or
  Postgres-only, never DuckDB alone), plus the frozen-key/frozen-module
  pins in `tests/test_repository_registry_pg_first_ratchet.py` and
  `tests/db_pg/test_repo_module_pg_first_ratchet.py` (no *new* full pair or
  DuckDB-only module either, even a well-formed one). The DuckDB ladder's
  ceiling is `src/db.py::FROZEN_DUCKDB_SCHEMA_VERSION`, gated by
  `tests/test_db_schema_version_frozen.py`.

**Existing DuckDB↔PG pairs stay under the pre-A3 rule until deleted:**

- **Touching a method on an existing `src/repositories/X.py` that still has
  a `_pg.py` sibling? Update `X_pg.py` in the same PR.** No exceptions for
  "I'll do PG later" — a frozen pair is "maintained", not "abandoned".
- **Cross-engine contract tests for existing pairs must stay green.**
  `tests/db_pg/test_<cluster>_contract.py` parametrizes both backends
  through the same assertion set. If you add a method to an existing pair,
  extend the contract test in the same PR.
- **Reach repos through the factory, never instantiate them directly** —
  unaffected by the ratchet, applies to every repo regardless of backend
  count. Two guards enforce this: `tests/test_backend_split_guard.py` is a
  **static** ratchet that scans for `get_system_db()` callers + direct repo
  instantiation, and the **dynamic** status-parity sweeps
  (`tests/db_pg/_parity_sweep_util.py`) drive both backends through a
  `TestClient` and diff the HTTP status of every parameter-free route. A
  route backed by a PG-only repo is legitimately expected to diverge; list
  it (route → one-line reason) in the sweep's `_PG_ONLY_ROUTE_EXEMPTIONS`
  (`dict[str, str]`) and the mechanism still requires
  `assert_pg_only_exemptions_fail_clean` to prove the DuckDB side answers a
  TYPED `501` (`body["error"] == "requires_postgres_backend"`) — never a raw
  500, and never an unrelated 4xx accepted just because it's also an error
  status.
- **No PG-only optimizations without a DuckDB fallback path** on an existing
  frozen pair — unchanged by the ratchet. If a query has a PG-native window
  function, the DuckDB sibling either uses the same syntax (DuckDB ⊇ PG in
  most window-function support) or implements an equivalent in DuckDB's
  flavor.

DuckDB-Quack (DuckDB 2.0, ~fall 2026) and any other future backend join
through the same factory layer regardless of how this freeze resolves; the
state machine in `src/db_state_machine.py` already reserves the enum value.

### New configuration values and secrets — runtime-resolved, no restart

Configuration today is spread over seven layers with five precedence levels
and four exceptions — see
[`docs/planning/configuration-surface-map.md`](docs/planning/configuration-surface-map.md)
for the map and its findings. The target is one registry-driven store
([proposal](docs/superpowers/specs/2026-09-21-single-source-config-design.md)),
which is **not built yet**. Until it is, every NEW configuration value or
secret follows the rule below, so nothing added now makes the sprawl worse or
has to be migrated twice.

**The rule: a new value is changeable on a running instance by an admin, and
takes effect without restarting the container, pod or VM.**

| What you are adding | Where it lives | How code reads it | How it is set |
|---|---|---|---|
| Non-secret setting (URL, timestamp, limit, mode, list) | a key in `instance.yaml`; default in the resolver, in code | `get_value("section", "key", default=...)` from `app/instance_config.py`, **inside the function that uses it**, on every call | `/admin/server-config`, wired in `app/api/admin.py`: declare the key in `_KNOWN_FIELDS` (the panel renders only declared keys and keys the overlay already holds, and the declared kind keeps a numeric or boolean key whose name contains `token`/`secret`/`key` from being masked as a credential); for a new section, add it to `_STATIC_EDITABLE_SECTIONS` **and** classify it in `_SECTION_BASELINE_EFFECT` (an unclassified editable section fails the module import). An on/off/mode knob is a `Switch` in `app/switches.py` instead (`docs/feature-flags.md`) |
| Secret (password, token, shared signing secret, API key) | the vault: a `system_secrets` row, Fernet-encrypted, named `<feature>/<name>` | `system_secrets_repo().get("<feature>/<name>")` on every call; `None` means the feature is off and fails clean | a write-only admin endpoint: `PUT`/`DELETE` plus a presence-only `GET`, `require_admin`, the value never returned and never written to the audit record. Take the route shape from `app/api/admin_slack_secrets.py`, but audit through `log_safe` (its `_audit` helper predates that rule), and meet every new-endpoint row of the sync-map in `CONTRIBUTING.md`: audit posture and catalog entry, a CLI command, an `_EXEMPT` classification with no MCP tool (vault writes are never MCP-exposed — "API coverage"), and the API reference |

Both paths are already live: an overlay save is picked up by every process
that shares the state disk within seconds (`_overlay_fingerprint`), and a vault row is read from the
database, so every replica sees a rotation on the next call.

**Not for a new value, whatever an existing neighbour does:**

- a new environment variable — neither `os.environ.get(...)` nor the
  `os.environ.get(X) or get_value(...)` "override" pair;
- a Terraform variable, `runtime_secret_env`, a GCP Secret Manager entry, or a
  fleet `tfvars` field — anything whose change needs an apply, a
  `vm_revision` bump or a reboot to reach the app;
- a hand edit of `/opt/agnes/.env` — the startup script rewrites it on every
  boot;
- a secret in `instance.yaml`, a `${VAR}` reference, or a `*_env` field that
  holds the *name* of an environment variable;
- reading the value once — at import, into a module-level constant, in
  `create_app()`, or behind an `lru_cache` — which turns a live setting into
  a restart-bound one. An object that is expensive to build keeps the value
  it was built from and rebuilds when the current value differs;
- `app.secrets.persist_overlay_token` — a legacy bridge that projects a vault
  secret into `os.environ` for readers that still call `os.environ.get`
  (marketplace PATs, the initial-workspace PAT, the Anthropic key). Keep it
  for those until their readers migrate; a new secret is read from the vault
  directly.

**The one exception is tier 0** — values needed before the store can be
opened or its encrypted rows read: `DATA_DIR`/`STATE_DIR`/`CONFIG_DIR`,
`DATABASE_URL`, `AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`,
`AGNES_ROLE`/`AGNES_WORKER_LANES`, `AGNES_COORDINATION_BACKEND`/`AGNES_REDIS_URL`,
`JWT_SECRET_KEY`/`SESSION_SECRET`, `AGNES_BOOTSTRAP_TOKEN`. A new tier-0 value
is rare, and the PR description says why it cannot live in the store.

**Worked example — mirroring issue reports to an external tracker.** The
intake URL and the cutover timestamp are keys of the `support:` section, made
editable in `/admin/server-config`. The two shared secrets are vault rows
`support/intake_secret` and `support/push_secret`, set through a write-only
admin endpoint. All four are read on every call. Turning the feature on for an
instance is an admin action on that instance — no Terraform, no Secret Manager,
no fleet PR, no restart. (`app/support_config.py` still reads all four from the
environment; it predates this rule and is the thing to migrate, not the
pattern to copy.)

Touching an existing value does not oblige you to migrate it, but do not add a
second source for it either: a value that already has an env override keeps
exactly the sources it has.

### Git commits & pull requests
- Keep commit messages clean and concise.
- **AI attribution:** the `Co-Authored-By: Claude …` commit trailer and the standard `🤖 Generated with [Claude Code](https://claude.com/claude-code)` PR-body footer are accepted — the agent tooling appends them and `main` already carries them. Nothing else advertises AI authorship: not commit subjects or bodies beyond that trailer, not PR titles, not code comments or docs.
- **A finished PR is ready, not draft — un-drafting is what starts the review.** `gh pr ready <N>` (or opening the PR non-draft) is the trigger for the whole automated pipeline: Devin reviews ready PRs and ignores drafts, so a finished PR parked in draft sits waiting for a verdict that never arrives, and with no verdict there is no approval and no queue entry. It is also a commitment — ready means "this lands as-is once the gates are green", not "someone please glance at this while I keep working", and nobody will come back to ask whether you meant it. Flip it when the change is complete, the `changelog.d/` CHANGELOG fragment is in, the test lane you owe is green, and the person you work for has shown they want the change shipped (their intent, not a particular phrase); an agent that cannot tell from what they asked for leaves the PR in draft and asks. What the review then finds, you fix on the ready PR.
- **Draft is for what is actually unfinished, or what you deliberately do not want merged** (`gh pr create --draft`) — work in progress, a branch opened early just for CI, a PR blocked on a question, one opened purely for discussion, a stack's safety-net branch. Those are the only reasons. A draft gets no Devin review, no bridge approval, no queue entry and only the light CI lane, so a PR you want reviewed leaves draft first.
- **Arm the two switches when you make it ready.** *Autofix* — Claude Code desktop's CI monitor (the CI popover's checkboxes, or `ccd_pr set_monitor` with `auto_fix` + `address_comments`, which are one switch on this machine) — wakes the session on CI failures, merge conflicts and review comments, so Devin's findings get addressed instead of polled for; outside the desktop app, run `python3 scripts/dev/pr_next_step.py <N>` (skill `pr-next-step`) after every push, since Devin posts a review only when it has findings and its `Devin Review` commit status is what says it is done. *Auto-merge* — `gh pr merge <N> --merge --auto` — hands the PR to the merge queue the moment the gates are satisfied. The bridge's approval holds only for a head Devin has analysed: a push dismisses it, and it comes back once Devin's `Devin Review` status on the new head is `success` and two minutes old (#3619), so an armed PR cannot reach the queue with a head Devin has not seen.
- **The chain, end to end:** ready → Devin reviews (typically ~15 min after the PR goes ready) → autofix wakes the session on its comments and you address them → a clean Devin verdict auto-approves an organization member's PR (`.github/workflows/devin-clean-approves.yml`) → armed auto-merge puts the PR in the merge queue, which tests `main` + the PR and merges it. Every link is automatic except addressing the findings: you make it ready, arm the two switches, and answer the review.
- **A PR answering a client-reported problem carries its tracker ID.** Client reports are tracked outside this repo (Linear, `TEAG-…`); the GitHub issue and the PR are where the engineering lives. Put the identifier in the PR title or body — `Fixes TEAG-123` — in the slot that would otherwise hold `Closes #123`, or in the branch name. Without it the PR never links back, so the client-side issue stays open while the work is merged and nobody can tell what shipped for whom: checked on 2026-09-15, **none of the 50 most recent PRs on this repo was linked to an issue**, because no branch or body had ever carried an identifier. Engineering work nobody outside asked for needs none of this — a GitHub issue is the whole record. The triage rules are in `.claude/skills/agnes-feedback-triage/SKILL.md`.
- **What lands a ready PR is the merge queue, not a review badge and not a human train.** Since 2026-09-07 `main` has a GitHub merge queue (ruleset *Merge queue on main*: merge-commit method, every entry in a group must be green) and the "require branch up to date" rule is off. To land a ready PR: `gh pr merge <N> --merge --auto` (or "Merge when ready" in the UI). The queue builds `main` + your PR (+ whatever else is queued), runs the required checks — `test` and `docker-build`, which `ci.yml` runs on the `merge_group` event — on that merged result once, and merges. **Never merge `main` into a PR because `main` moved**; the queue does that, and a PR sitting BEHIND is normal. Entry to the queue needs one approving review, evaluated by the queue itself, so ruleset bypass does not help there; for an organization member's PR a clean Devin verdict supplies it automatically (`.github/workflows/devin-clean-approves.yml`, dismissed again by a later Devin review that lists issues), so the gate is CI green + Devin clean, while an outside collaborator's PR needs a human approval and the release-cut PR is approved by `release-cut-approve.yml` (by a person only while its token is missing) — what an agent waits on is Devin's verdict or that named approver, never the badge ([`docs/RELEASING.md`](docs/RELEASING.md) → *Landing PRs through the merge queue*). The hand-driven `Train N: #…` merges are retired: CHANGELOG fragments removed the collisions that made the train's resolution role necessary.
- The release-cut PR goes through the same queue. Queue it after the feature PRs you want in that version have landed; a fragment merged after the cut PR opened simply rides the next cut, and a cut PR that conflicts with `main` is closed and re-dispatched, never hand-resolved (same section).
