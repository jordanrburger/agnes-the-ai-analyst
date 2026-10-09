# C4 code map — design

Status: approved 2026-10-08 · Owner: Ondřej Hlaváček

> **Revision 2026-10-09.** At the owner's request the per-file code map was
> removed: elements carry no `code` property, `scripts/c4.py` has no coverage
> check and no `where` (replaced by `show <id>`), `CODEMAP.md` became
> `MODEL.md`, and `tests/test_c4_model.py` is no longer a repo-wide gate — it
> runs when `docs/c4/` or `scripts/c4.py` changes. Everything below about code
> ownership, coverage roots, globs and `where` is superseded; the model,
> relationships, views, `diff`, the generated files and the review rules stand.

## Goal

Turn the C4 model in `docs/c4/` into a map of the source that coding agents
use to orient themselves when they build features and maintain the system,
and keep it true as the code changes.

Three outcomes define done:

1. **Orientation.** For any source file an agent can find the component that
   owns it, what that component does, and what it talks to — and the reverse,
   from a capability to its files.
2. **Visible in a pull request.** An architectural change is readable in the
   PR: the DSL diff, Mermaid diagrams GitHub renders in the diff, and an
   "Architecture delta" section in the review report.
3. **Guarded.** CI fails when code appears or disappears without the model
   following; reviewer agents and Devin check what CI cannot see — new
   relationships, containers and external systems.

## Context

`docs/c4/` exists since 2026-09-01: a Structurizr DSL workspace (75
elements, five views rendered to `docs/diagrams/agnes-c4-*.svg` and embedded in
`ARCHITECTURE.md`), a regex lint `scripts/validate_c4.py`, and
`tests/test_c4_model.py`. It reads well as an overview, but:

- no element points at source code;
- it covers a fraction of the code (2 663 source files under `src app cli
  connectors services web`): the React SPA, the CLI internals, `services/`,
  the semantic layer, the marketplace, corporate memory, the wallet and voice
  are absent;
- the only rendered output is SVG, whose diff nobody reads;
- nothing fails when the code moves on.

An audit of the model against the code (six read-only mapping agents, every
finding cited `file:line`) found 102 discrepancies: 24 claims the code
contradicts, 44 important omissions, 16 stale descriptions, 18 minor ones. The
contradictions this design corrects are listed under *Drift corrections*.

## Decisions

| Decision | Choice |
|---|---|
| Coverage strictness | Every source file under the coverage roots belongs to exactly one element |
| PR visibility | Generated `docs/c4/CODEMAP.md` + `docs/c4/DIAGRAMS.md` (Mermaid), freshness-tested; `c4.py diff` in review; no new CI job, no Docker in CI |
| Model | Extend the one existing model; no second model |
| `role: api` diagrams | One code-map diagram per group, not one diagram of ~70 components |
| `scripts/`, `infra/`, `migrations/`, `config/` | Outside the coverage roots in v1; globs may still point there |
| Devin rule | Blocking, narrow: a new container, external system or datastore with no element |

## The model

### Code ownership

Each component carries its source globs in a Structurizr property:

```
wkOrchestrator = component "SyncOrchestrator" "…" "Python, DuckDB" {
    properties {
        "code" "src/orchestrator.py src/orchestrator_security.py"
    }
}
```

What must be covered is configuration of the model itself, as workspace
properties:

```
workspace "Agnes" "…" {
    properties {
        "codeRoots" "src app cli connectors services web"
        "codeExclude" "**/tests/** **/*.test.ts **/*.test.tsx **/*.spec.ts web/gates/** …"
    }
```

Rules, enforced by `scripts/c4.py check`:

- every tracked or untracked-but-not-ignored file under a `codeRoots` entry
  that no `codeExclude` glob matches is owned by **exactly one** element.
  When globs of several elements match a file, the most specific glob wins —
  the one with the longest literal part before its first wildcard, an exact
  path beating any wildcard — so `app/web/static/js/chat*.js` can carve the
  chat client out of `app/web/static/**`; equally specific globs of two
  elements are an error;
- every `code` glob owns at least one existing file — tracked, or untracked
  and not ignored, anywhere in the repository (no dead globs). A glob may point
  outside the roots (`migrations/**`, `Caddyfile`); it is then not required but
  still checked for life;
- every component has `code`; a container may carry `code` itself when it has
  no components (scheduler, egress-proxy, apps-runner); people and software
  systems carry none.

Glob syntax: `*` matches within one path segment, `**` any depth (`a/**` is
everything below `a`, `**/x` is `x` at any depth), `?` one character. Character
classes and braces are refused, so a glob stays readable.

The real Structurizr parser accepts `properties` on the workspace and on
components, `group`, and `element.group==` view expressions — verified with
`structurizr/structurizr` before this design was approved.

### Containers

| Id | Name | Change |
|---|---|---|
| `caddy` | Caddy | code `Caddyfile deploy/caddy/**` |
| `spa` | Web SPA | **new** — React app in the browser for every `spa: true` route |
| `api` | role: api | ~70 components in 13 groups |
| `gateway` | role: gateway | ~17 components; broker moves out to `api` |
| `worker` | role: worker | ~22 components |
| `scheduler` | Scheduler | code `services/scheduler/**`; plain HTTP + bearer to `app:8000` |
| `migrate` | Schema migrator | **new** — one-shot `alembic upgrade head`; code `migrations/**` |
| `appsRunner` | apps-runner | code `services/apps_runner/**` |
| `egressProxy` | egress-proxy | code `services/egress_proxy/**`; real target is allowlisted public hosts |
| `dataAppsEgressProxy` | dataapps-egress-proxy | **new** — second instance of the same image for data apps |
| `telegramBot` | Telegram bot | replaces `surfaceBots`: Slack runs inside the gateway, Teams is not wired |
| `sandbox` | Chat sandbox | code `app/chat/runner.py app/chat/relay.py app/initial_workspace_default/**` |
| `kaiAgent` | kai-agent engine | **new** — external turn engine next to Agnes; dev stub `services/kai_engine_stub/**` |
| `dataApp` | Hosted data app | reached through `api`, not Caddy |
| `coordination` | Coordination backend | code `app/coordination/**` |
| `appState`, `extracts`, `analytics` | stores | unchanged roles, corrected writers |
| `stateDisk` | Instance data disk | **new** — `DATA_DIR` outside the extracts tree: overlay, uploads, sessions, clones, file corpora |
| workstation: `cli`, `localAnalytics`, `claudeCode`, `codex` | | `codex` **new**; `cli` gets ~16 components |

### Component groups

| Container | Groups |
|---|---|
| `api` | Platform · Identity and access · App state · Data access and query · Semantic layer · Knowledge and memory · Agents and MCP · Artifacts · Marketplace, store and library · Data apps · Admin and observability · Wallet and voice · Web UI |
| `gateway` | Session lifecycle · Sandbox and workspace · Agent runs and answers · Surfaces |
| `worker` | Job runtime · Data path · Document path · Knowledge and analytics |
| `cli` | Core · Data · Workspace convergence · Content · Admin |
| `spa` | Runtime · Pages |

Shared libraries under `src/` belong to the container whose process mainly runs
them; other users appear as relationships. All repositories under
`src/repositories/` are one component next to the factory: the table family is
in the file name, and a component per family would duplicate it.

### External systems

Existing: cloud providers (`aws`, `azure`, `gcp`), data sources (`keboola`,
`bigquery`, `databricks`, `snowflake`, `jira`, `sharepoint`), identity
(`entra`, `googleWorkspace`), models (`anthropic`, `vertex`, `openaiCompat`),
`objectStore`, `marketplaceRepos`, `slack`, `telegram`, `clientApp`.

New, each verified in code by the mapping agents: `oidcIdp` (Okta and other
OIDC SSO), `smtpRelay`, `otlpCollector`, `webhookReceivers` (owner-registered
webhooks, conversation export, operator mirrors), `supportTracker`,
`externalMcpServers`, `mcpClients`, `twilio`, `geminiLive`, `evmChain`,
`x402Network`, `duckdbExtensions`, `gitHosts`, `llmDispatcher`, `e2b`.
`clientApp` also covers trigger senders.

### Drift corrections

| Model today | Code |
|---|---|
| Secret broker and `AgentPrincipal` are gateway components | `app/api/broker*.py` is mounted in every role; role-split sends `/api/broker/*` to api. Broker and agent authority become api components; the gateway keeps the turn-handoff seams |
| Broker forwards to an OpenAI-compatible gateway | it forwards to Anthropic, Vertex or the optional LLM dispatcher; OpenAI-compatible calls come from `connectors/llm` users |
| `caddy -> dataApp` RBAC-gated ingress | Caddy proxies `/apps/*` to the app; `app/api/data_apps_proxy.py` checks RBAC and proxies to the container |
| Caddy forwards chat WebSockets to the gateway | the routing rule sends `/api/chat/*`, `/api/notifications/ws` and `/api/slack/*` to the gateway |
| `gateway -> sandbox` over stdio | the gateway posts stdin to apps-runner and reads frames from its stream endpoint; the kai provider talks HTTP + SSE to kai-agent |
| `remote engines -> snowflake` | `src/remote_engines.py` registers BigQuery and Databricks; Snowflake runs through the DuckDB extension |
| Worker is the only writer to the analytics plane and the extracts tree | api requests also rebuild (Jira webhook, data-app write-back, collections ingest, remote Keboola registration) |
| Job leases in coordination | jobs table, `FOR UPDATE SKIP LOCKED`, `LISTEN agnes_jobs`; coordination only for specific per-job leases |
| Google group sync nightly via Cloud Identity | Admin SDK Directory at sign-in and on a 15-minute staleness check |
| Access gates write an audit row on refusal | `AuditFallbackMiddleware` records refusals on routes with a declared action |
| Anonymization writes corpus rows | the SharePoint crawler writes them through `src/ingest/runner.ingest_file` |
| Surface bots: Slack, Telegram, Teams in one process | only Telegram is a process; Slack runs in the gateway; Teams is not wired |
| Telegram relays chat | Telegram sends notifications and verification codes |
| `egressProxy -> api` | the sandbox reaches Agnes directly (`NO_PROXY`); the proxy refuses private ranges |
| Scheduler over HTTPS | plain HTTP on the compose network with a bearer token |
| SharePoint writes `extract.duckdb` | it writes corpus files and facts into app state |

### Views

`views.dsl` keeps the five human figures, keys `agnes-c4-*`. The three
component figures switch from `include *` to an explicit list of elements, so
they stay readable as the model grows; context and container views stay
`include *`. They are re-rendered to SVG with `scripts/dev/render_c4.sh`.

The code-map diagrams are **derived**, not declared: `c4.py generate` draws one
per container, or one per group in a grouped container, each showing the
components and every element they have a relationship with. They live only in
`DIAGRAMS.md`.

## Tool: `scripts/c4.py`

Standard library only; replaces `scripts/validate_c4.py`.

| Command | Does |
|---|---|
| `check` | lint (dangling references, `!include` targets, braces, duplicate ids, view tags no element carries) + coverage (unmapped file, overlap, dead glob, component without `code`) + freshness of the two generated files |
| `where PATH…` | owning element, its container and group, description, outgoing and incoming relationships; for a directory, the elements owning files under it; for an unmapped file, where to add a glob |
| `diff [--base REF]` | Markdown delta against `REF` (default `origin/main`): elements and relationships added, removed and changed, including `code` globs; the base model is read with `git show` |
| `generate` | writes `docs/c4/CODEMAP.md` and `docs/c4/DIAGRAMS.md` |

The parser accepts the subset the model uses, one statement per line:
`workspace`, `model`, `views`, `styles` (skipped), `properties`, `!include`,
`!impliedRelationships`, `person`, `softwareSystem`, `container`,
`component`, `group`, `tags`, relationships `a -> b "label" "technology"`,
and `systemContext` / `container` / `component` views with `include` and
`exclude` of `*`, identifiers, `"element.tag==X"` and `"element.group==X"`, and
`autoLayout`. Anything else fails with file and line.

`CODEMAP.md` lists, per software system and container: description, `code`,
and per group the components with description, `code`, *Uses* and *Used by*.
It omits file counts so that a new file in an already-covered directory does
not change it. Both files are written as UTF-8 with LF line endings. `DIAGRAMS.md` holds a Mermaid flowchart per declared view and per
derived code-map diagram.

## CI

- `tests/test_c4_model.py`: `check` passes on the real repository; negative
  fixtures in a temporary git repository prove each guard fails (dangling
  reference, unmapped file, overlap, dead glob, component without `code`,
  stale generated file); `where` names the owner of a real file; `diff` reports
  a component added between two commits; the three existing figure tests stay.
- `scripts/ci/ci_scope.py`: the test joins `REPO_WIDE_GATES`, so it runs on
  every code PR; `docs/c4/` joins the impactable roots and maps to the test, so
  a PR that edits the model does not fall back to the full suite.

## Review

- `agnes-reviewer-rules` gains §12 *C4 architecture model*: run
  `python3 scripts/c4.py diff --base <base>` and include the delta; **Missing**
  when the diff adds a process or service, a datastore, an external system or
  outbound destination, a connector, or a call between components the model
  does not show; **Warning** when a changed element's description no longer
  matches what its code does.
- `agnes-review-consolidator` carries an *Architecture delta* section.
- `REVIEW.md` §5 for Devin: a new container, external system or datastore
  with no element is a bug.
- `CONTRIBUTING.md` sync-map: two rows — new source file → a `code` glob (CI
  guard), new container / external system / relationship → the model (review
  only).
- `.claude/rules/c4-model.md` path rule for `docs/c4/**`; `agnes-builder`
  gains a step; `CLAUDE.md` gains a short *Orientation* paragraph; the Codex
  layer is regenerated with `scripts/dev/sync_codex_kit.py`.

## Out of scope

- SVG freshness is not guarded; figure views change rarely once they list
  their elements.
- Mermaid diagrams are this tool's evaluation of the views; the authoritative
  compile stays `render_c4.sh`.
- `scripts/`, `infra/`, `migrations/` and `config/` coverage.
- Removing dead code found by the audit (`src/category_icons.py`,
  `services/teams_bot/sigverify.py`); it is mapped and reported, not deleted.

## Verification

`python3 scripts/c4.py check`, `pytest tests/test_c4_model.py`, the impacted
lane, `scripts/verify_syncmap.py`, the real Structurizr parser through
`scripts/dev/render_c4.sh`, an adversarial check of the model's descriptions and
relationships against the code by read-only agents, `/agnes-review`, and a Codex
review of the PR.
