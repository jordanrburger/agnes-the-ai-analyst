# Feature flags

Canonical convention for gating a feature on/off in Agnes (#1022). Before this,
gating was heterogeneous — some flags read `instance.yaml` directly, some
consulted an env var only, some duplicated the truthy-string parsing inline.
This doc is the one pattern every new flag follows.

## The convention

**Naming.** A feature that owns a config section uses `<section>.enabled`
(e.g. `chat.enabled`, `guardrails.enabled`, `studio.enabled`,
`data_apps.enabled`). A small or experimental toggle with no section of its
own lives under the reserved `features.<name>` namespace instead of inventing
a top-level key.

**Resolution order**, identical for every flag:

```
env var  >  server-config overlay (DATA_DIR/state/instance.yaml)  >  instance.yaml (static base)  >  default
```

The middle two collapse into one step in code: `config/loader.py` deep-merges
the writable admin overlay over the static `config/instance.yaml` at load
time (see `app/instance_config.py::load_instance_config`), so
`get_value(*keys)` already returns the fully-resolved value. A flag's
resolver is therefore just:

```
env var (if set)  >  get_value(*keys)  >  default
```

**Env var naming**: `AGNES_<SECTION>_ENABLED` (uppercased section name), e.g.
`AGNES_CHAT_ENABLED`, `AGNES_STUDIO_ENABLED`, `AGNES_GUARDRAILS_ENABLED`,
`AGNES_DATA_APPS_ENABLED`. Terraform/infra-friendly — operators can flip a
flag per-deployment without touching the YAML.

**Truthy parsing** is shared across every boolean config/env value in Agnes,
not just feature flags: a Python `bool` passes through unchanged; a string is
false only for `"0"`, `"false"`, `"no"`, `"off"`, or `""` (case-insensitive) —
everything else, including an unrecognized typo, is true. This avoids a
truthy operator intent silently degrading to disabled because of a casing
mismatch.

**Default posture**: **new user-visible features default OFF** (`default=False`).
One flag is grandfathered on (`guardrails`) because it shipped enabled before
this convention existed and flipping it off by default would be a breaking
change for existing instances — don't use it as a precedent for a new flag's
default.

`studio` was the other grandfathered flag and is now `false`. That was a
deliberate behavior change, not a drift: the admin cleanup retired four
surfaces the Library builders had replaced, so `studio` joined the three new
off-by-default flags (`news`, `knowledge_digests`, `contribute_skill`) rather
than staying on for continuity. It is the precedent for *retiring* a surface —
default the flag off, leave the pages and the API in place, and gate the entry
points as well as the routes so nothing on screen links to a redirect.

## The helper

`app/instance_config.py::feature_enabled`:

```python
def feature_enabled(*keys: str, env_var: str | None = None, default: bool = False) -> bool:
    ...

feature_enabled("chat", "enabled", env_var="AGNES_CHAT_ENABLED", default=False)
```

Every flag resolver in the codebase (`get_studio_enabled`,
`get_guardrails_enabled`, the `chat.enabled` / `data_apps.enabled` read
sites) delegates to this function — nothing re-derives the truthy-string
rule or the env-over-yaml order by hand.

Two exceptions, by necessity rather than choice: `app.chat.config.load_chat_config`
parses a *caller-supplied* `instance.yaml` path, not the process-global merged
config `get_value()` reads from. Its `chat.enabled` resolution therefore reuses
only the shared truthy-parsing primitive (`app.instance_config.coerce_flag_value`)
rather than calling `feature_enabled` directly — the value *source* differs, the
resolution *order* and *parsing rule* do not.

This has a production consequence, not just a test one: `app/main.py` boots chat
from `load_chat_config(DATA_DIR/state/instance.yaml)` — the writable
server-config **overlay file alone**. A `chat.enabled` set only in the static
`config/instance.yaml` base is invisible to the chat runtime; enable chat via
the `/admin/server-config` editor (which writes the overlay) or the
`AGNES_CHAT_ENABLED` env var. The `/admin/server-config` flag inventory resolves
its `chat` row from the same overlay-only source the runtime uses, so the panel
always reflects what the app actually does.

`chat.approvals_enabled` (the `chat_approvals` flag) is the second exception,
for the same reason and with the same consequences: the chat gate reads it off
`load_chat_config`, so setting it in the static base config alone has no effect
— use the `/admin/server-config` editor or `AGNES_CHAT_APPROVALS_ENABLED`. Both
flags resolve their panel row through `_chat_flag_runtime_view`
(`app/api/admin.py`), fed by `_CHAT_RUNTIME_FLAGS` — a `{flag name: ChatConfig
attribute}` map derived from each switch's `runtime_view` field (see
`Switch.runtime_view` below), not hand-maintained. A third chat-resolved flag
needs only `runtime_view` set on its `Switch` entry — the map, and the panel
row, follow automatically. `switch_value()` refuses to resolve any switch that
declares `runtime_view` (it raises `ValueError` rather than silently reading
the wrong source) — see the caveat under "How to add a switch" below.

## The registry

`app/switches.py::SWITCHES` is a tuple of `Switch` entries, one per
operator-facing toggle. Each entry declares:

- `name`, `config_keys`, `env_var` — identity and where the value can come
  from, in the resolution order above.
- `kind`, `default`, `options` — `kind="bool"` for a toggle; `kind="select"`
  with `options` for an enum knob (`experience`, `nav_style`); `kind="int"`
  for a bounded integer knob (`acl_max_stale_hours`, `acl_sync_interval_hours`,
  `acl_sweep_interval_days`, `access_policy_auto_snapshot_max_bytes`). `theme` is
  still resolved by its own function outside the registry, pending migration.
- `on_invalid` — what a `select` switch does with a token not in `options`:
  `"default"` (the default) falls back to `default` silently, `"raise"`
  fails loudly at read time instead of guessing wrong (use for a switch
  where a bad value is worse than a crash, e.g. a backend selector). Ignored
  for non-`select` kinds.
- `effect` — what the running system can do with a new value: `live` (read
  per request — a save takes effect immediately), `restart` (read at boot —
  a save is stored and applies after a restart), or `deploy` (not a section
  of `instance.yaml` at all; it's what the container was started with, so
  there is nothing to write).
- `category` — the settings-panel display group (`product` / `operations` /
  `locked`), independent of `editable`: a `product` row can still be
  read-only.
- `editable` / `lock_reason` — whether the admin UI offers a write path for
  this switch, and, when it doesn't, the operator-facing reason: nothing to
  write (`effect="deploy"`), a deliberate security lock, or an unmet
  dependency. `editable` has no default — every entry states it explicitly,
  because `POST /api/admin/server-config` validates only the section name
  and then deep-merges the patch, so `editable=True` on one switch exposes
  every key in that switch's section, not just the switch's own key. Most
  switches in the table below are editable; the locked rows (`data_apps`,
  `data_apps_allow_same_origin`, `kai_broker_mcp_enabled`, `agent_profiles`)
  each state their reason in the table — e.g. `data_apps` is read per
  request, but the `apps_runner` sidecar it gates sits behind the `apps`
  Compose profile, so flipping it live would surface a feature with no
  backend running. `extraction` (a static section, not a switch — see its
  own note below) is editable (reversed from its original deploy-time-only
  stance) but is still not a simple case: a deploy-time env var can pin
  either of its two producer leaves ahead of a web save, and the panel
  refuses a write to a pinned leaf instead of accepting one the runtime
  would never read.
- `danger` — marks a switch whose flip is high-risk enough to warrant its
  own confirmation copy in the panel — the per-switch analog of the
  section-level `_DANGER_SECTIONS` gate in `app/api/admin.py` (`auth`,
  `server`). Not consumed anywhere yet; reserved for a future per-switch
  confirmation dialog. Every switch today leaves it at the default `False`.
- `runtime_view` — non-`None` for a switch whose *running* value is not read
  from the merged config, per the "Two exceptions" above: the `ChatConfig`
  attribute name holding the resolved flag (`chat`, `chat_approvals`,
  `chat_bootstrap_marketplace` and `chat_provider` are the current four). `switch_value()` raises `ValueError` for any switch that
  sets this rather than risk returning a value the runtime does not
  actually use — see "How to add a switch" below.
- `purpose`, `issue`, `introduced`, `default_on_since` — the lifecycle fields,
  see "Lifecycle of a feature switch" below. `purpose` is required on every
  entry; the other three are required or forbidden depending on it.
- `description` — the operator-facing summary shown in the panel and in the
  table below.

`app.instance_config.FEATURE_FLAGS` is the same tuple under its historical
name (`FeatureFlag` is an alias for `Switch`), so existing imports and the
resolution helper above keep working unchanged.

The registry backs the read-only **Feature flags** panel on
`/admin/server-config` (fed by the `feature_flags` block in
`GET /api/admin/server-config`), so an operator can see every switch's
effective value, where it came from (`env` / `config` / `default`), and
whether they can change it — and why not, when they can't — without
grepping the codebase. `app/api/admin.py::_EDITABLE_SECTIONS` is derived
from the same registry: any config section holding at least one
`editable=True` switch is automatically writable, so shipping a new
editable switch can no longer leave its section rejecting saves — the gap
that shipped `mcp.allow_query_param_token` without a write path.

## Lifecycle of a feature switch

**What needs a switch.** A *feature* is a change that a user, an admin or an
agent can newly see or use, or that changes how an existing capability behaves
for them: a new page or route, an API endpoint, a CLI command, an MCP tool,
agent behaviour, an integration or a new outbound destination, a background
job with a user-visible effect, a changed behaviour of an existing feature.
*Not a feature*, so no switch: a bug fix that restores intended behaviour, a
security fix, a copy or text change, a refactor, internal tooling, CI, tests,
dev skills and agents, documentation, a performance change with no behaviour
change. When in doubt, it is a feature.

**Every new feature ships behind a rollout switch**: a `Switch` with
`purpose="rollout"` and `default=False`, whose feature code path is unreachable
while it is off. One switch gates one feature; a feature split across several
PRs reuses its switch.

**The three purposes** (the `purpose` field):

- `rollout` — gates a new feature through the lifecycle below. Temporary by
  design.
- `kill` — a permanent emergency off switch for a shipped capability, default
  on.
- `config` — a permanent setting (mode, limit, integration toggle, security
  posture) that admins choose per instance. Not part of a feature rollout.

**The lifecycle of a rollout switch:**

1. **New.** The switch exists with `default=False`. The feature is off on every
   instance until that instance's admin turns it on in `/admin/server-config`.
2. **Done (shipped).** The feature has run switched on across every instance of
   the managed fleet for at least 14 days with no regression attributed to it.
   A PR then flips the switch to `default=True`, records the date in
   `default_on_since` and states the evidence in its description: which
   instances, since when, no open regression.
3. **Removed.** Within 30 days after `default_on_since`, a PR deletes the
   switch and the switch-off code path. Alternatively that PR deliberately
   reclassifies the switch as `purpose="kill"` with a one-line reason in its
   `description`.

A rollout switch with `default=True` whose `default_on_since` is more than 30
days old is **overdue**.

**The fields:**

| Field | Required | Meaning |
|---|---|---|
| `purpose` | every switch | `rollout`, `kill` or `config` |
| `issue` | a rollout switch added from now on | number of the GitHub issue of the feature; never shown in user-visible text |
| `introduced` | every rollout switch | ISO date the switch was added |
| `default_on_since` | a rollout switch with `default=True`; forbidden otherwise | ISO date the default was flipped to on |

Rollout switches that predate the `issue` field are grandfathered in a frozen
set in `tests/test_switches.py`. That set may only shrink: give a switch its
`issue` (or remove the switch) and delete its name from the set.

**Flipping a default.** Edit the entry: `default=True` and
`default_on_since="<today, ISO>"`. Put the 14-day evidence in the PR
description.

**Removing a switch.** Delete the `Switch` entry, its row in the table below and
the switch-off code path, keeping the on path at each read site, and drop any
documentation text that names the switch. To keep it as a permanent kill switch
instead, set `purpose="kill"`, drop `default_on_since` and say why in
`description`.

**The weekly check.** `.github/workflows/switch-lifecycle.yml` runs every
Monday and on demand. It runs
`python3 scripts/dev/switch_lifecycle.py --overdue-days 30`, which lists every
rollout switch with its age and state (new, default-on, overdue), writes the
report to the job summary and fails when a switch is overdue. It never runs on
a pull request.

## How to add a switch

1. Choose the purpose. A new feature is `purpose="rollout"` with `default=False`,
   `issue=<the feature's GitHub issue number>` and `introduced="<today, ISO>"`.
   A permanent kill switch is `kill`, a permanent per-instance setting is
   `config`. See "Lifecycle of a feature switch" above.
2. Pick a name and config key: does the switch own a config section
   (`<section>.enabled`), or is it small enough for `features.<name>`? Also
   decide its `effect` (`live` / `restart` / `deploy`) and whether it's
   `editable` — most switches are; give the others a `lock_reason`.
3. At the read site, call `switch_value("<name>")` instead of hand-rolling
   `os.environ.get(...)` / `get_value(...)`. **Caveat:** this only works if
   the switch's runtime actually reads the merged config `switch_value()`
   resolves from. If your read site instead boots from its own
   caller-supplied config — as `chat` and `chat_approvals` do, from
   `load_chat_config(DATA_DIR/state/instance.yaml)`, the writable overlay
   file alone — declare `runtime_view` on the `Switch` entry instead (step 4)
   and give the panel its own resolver alongside `_chat_flag_runtime_view`
   in `app/api/admin.py`. `switch_value()` raises `ValueError` for any
   switch that sets `runtime_view`, so this cannot be discovered by a quiet
   wrong answer — only by the exception.
4. Append a `Switch` entry to `SWITCHES` in `app/switches.py` with a short
   operator-facing `description`.
5. Add a row to this doc's flag list below (or update the section it belongs
   to) so operators reading `docs/feature-flags.md` see it without reading
   the registry source.
6. See `CONTRIBUTING.md`'s sync-map — a new user-visible switch is a
   tracked row there too.

## Current flags

Not a switch, and not in this table: BigQuery's enforcement mode
(`service` or `passthrough`). It is a property of each BigQuery source
connection and, as an override, of a single table, so it lives on those rows
rather than in `instance.yaml`; the earlier `data_source.bigquery.enforcement_mode`
key is retired. See [`source-permissions.md`](source-permissions.md#where-the-mode-is-set).

| Flag | Config key | Env var | Default | Editable | Notes |
|---|---|---|---|---|---|
| `session_analysis` | `session_analysis.enabled` | `AGNES_SESSION_ANALYSIS_ENABLED` | `false` | yes | On-instance conversation facet extraction (`/admin/session-analysis`): distills every conversation, chat and uploaded analyst session alike, into PII-free facets. Off by default because it COSTS ONE LLM CALL PER CONVERSATION and turning it on starts a pass over existing history — price it first at `POST /api/admin/session-analysis/backfill/estimate`. Postgres-only; needs a restart to register its scheduler rows, though the page's "Run now" processes a batch without one. |
| `session_analysis_clustering` | `session_analysis.clustering.enabled` | `AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED` | `true` | yes | Leaf-topic clustering over the facets above — the Topics section of `/admin/session-analysis`. On by default whenever `session_analysis` is on. Makes NO LLM calls of its own (bge-small is self-hosted, KMeans is local) but REQUIRES the `agnes[embeddings]` extra for the embedding model and scikit-learn; without it the page and `GET /status` say so rather than failing. Needs `session_analysis` on as well; the scheduler registers its row within about a minute. |
| `session_analysis_hierarchy` | `session_analysis.hierarchy.enabled` | — (no environment override) | `false` | yes | The Conversation Theme → Category → Topic hierarchy on `/admin/session-analysis`: the taxonomy table with each node's health and 4-week success trend, What changed, the drill-through panel with rename, move, merge and retire, and the Theme, Topic and text search filters on the Conversations tab. Off: the page keeps its Themes, Categories and Topics tables, and the `q`, `theme` and `topic` parameters of `GET /api/admin/session-analysis/facets` and `trend` of `GET /api/admin/session-analysis/taxonomy` answer 404. Needs `session_analysis` on. Postgres-only. Live. |
| `session_analysis_failure_issues` | `session_analysis.failure_issues.enabled` | — (no environment override) | `false` | yes | Files recurring tool failures and capability gaps found by session analysis as issue reports from `system:session-analysis`: one report per tool or gap once enough conversations from enough users fail the same way (`min_conversations`, `min_users`, `window_days` under the same block), with later failing conversations added as comments. Reports appear in `/admin/issues` and reach the support tracker whenever the support mirror is configured; they never become memory or skill proposals. Needs `session_analysis` on. Postgres-only, no LLM calls. Off by default until a week on the internal dev instance shows it is not noisy. Live — the scheduler registers its daily row within about a minute. |
| `corporate_memory_v2` | `corporate_memory_v2.enabled` | — (no environment override) | `false` | yes | The rebuilt corporate memory. Session analysis records what users teach, correct or find missing as memory signals (`GET /api/memory/signals`). Adds one LLM call per lesson found, not per conversation. Needs `session_analysis` on. Postgres-only. While off (the default), or on the DuckDB backend, no corporate memory is delivered: the memory bundle, `agnes pull`'s domain bundles and the chat sandbox's memory files are empty, and there is no legacy store to fall back to (removed in M7 part B, #3838). Live — read per call, no restart. |
| `company_decisions` | `company_decisions.enabled` | — (no environment override) | `false` | yes | The company decision log: binding decisions recorded by people with decision rights on a memory domain and delivered to agents as authority. Postgres-only. While off (the default), the decision API answers 404 and its MCP tools are hidden. Live — read per call, no restart. |
| `memory_trust_upstream_approval` | `corporate_memory_v2.trust_upstream_approval` | — (no environment override) | `false` | yes | A create or update proposal that came from a note Keboola Kai already approved is applied without a second person when its memory check passes, it names one domain, has no conflict or directive finding and an organisation-wide audience. Inert until memory checks exist. Needs `corporate_memory_v2` on. Live — read per call, no restart. |
| `semantic_annotations` | `semantic_layer.annotations_enabled` | — (no environment override) | `false` | yes | Semantic annotations: an admin's reviewed caveats and corrections to a semantic model a source owns (`POST /api/admin/semantic-findings`, approved in the memory review queue). Annotations reach readers only while the switch is on, and with it off the admin routes answer `409 feature_disabled`. Reconcile runs at every sync regardless of the switch: an annotation whose source text changed is suspended, one whose object or model is gone is orphaned, and none is ever deleted. Postgres-only. Live: document readers follow on the next call; projected glossary, metric and column descriptions follow at each source's next sync. |
| `studio` | `studio.enabled` | `AGNES_STUDIO_ENABLED` | `false` | yes | Authoring Studio: `/admin/studio`, its per-domain builders, the `/admin/studio/suggestions` moderation queue, their nav + command-palette entries, and the public suggestion API (403 when off). Was grandfathered ON; **off by default since the admin cleanup** — the Library builders (`/library`, "+ New") do the same authoring jobs, so two surfaces offered one job. Nothing is deleted: set it true to restore the whole surface. |
| `news` | `features.news_enabled` | `AGNES_NEWS_ENABLED` | `false` | yes | In-product news: the `/admin/news` editor, the `/news` reader, the `/home` "What's new" strip, and the rail + palette entries. Off by default since the admin cleanup. Hides UI only — `/api/admin/news/*` keeps serving and a published version stays in the table, so turning it on restores the surface with its content intact. |
| `knowledge_digests` | `features.knowledge_digests_enabled` | `AGNES_KNOWLEDGE_DIGESTS_ENABLED` | `false` | yes | The `/admin/knowledge-digests` admin PAGE and its nav row. Off by default since the admin cleanup. Deliberately narrow — gates the page, not the feature: `/api/admin/knowledge-digests/*`, `agnes admin digest`, the digest scheduler job and `agnes pull`'s digest delivery are untouched, so an instance already running digests keeps running them headlessly. |
| `contribute_skill` | `features.contribute_skill_enabled` | `AGNES_CONTRIBUTE_SKILL_ENABLED` | `false` | yes | The paste-a-SKILL.md publish page (`/admin/contribute-skill`), the landing target for an external "Load skill to Agnes" button. Off by default since the admin cleanup — the Library's skill builder is the supported path. While off, the page redirects home, so a stale external button cannot publish past it. |
| `store_moderation` | `features.store_moderation_enabled` | `AGNES_STORE_MODERATION_ENABLED` | `false` | yes | The Moderation & Trust hub (`/admin/store`), its nav row, its palette row and the `g v` shortcut. Off by default: each of its three zones has a nearer door (Submissions' own nav row, `/admin/marketplaces`, and verification's own `store.verification_enabled`), so the hub was a landing page for links the column already carries. Hides UI only — the store APIs and `/api/admin/share-requests*` keep serving, so a queued agent share stays decidable on Agents → Requests (`/admin/agents/requests`). |
| `issue_reports` | `features.issue_reports_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | The "Report a problem" rail/user-menu entry, its dialog, `/me/issues` and `/admin/issues` (TCRD-396). Off by default: the feature shipped ahead of an agreed support channel and reached every instance with no way to withhold it. Also requires a Postgres-backed instance (`issue_reports`/`issue_comments` are a PG-only table pair, A3 ratchet) — turning this on does nothing on DuckDB. Hides UI only — `/api/issues/*` keeps serving, so a report already filed stays visible to its author and to admins via the API; the operator webhook notification drops its now-dead `/admin/issues` link the same way, keeping only the CLI command. |
| `knowledge_search_relevance_floor` | `features.knowledge_search_relevance_floor` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | `GET /api/knowledge/search` and `GET /api/collections/search` (web search box, `agnes search`, `agnes collections search`, MCP `knowledge_search` and `collections_search`) return only results that match the query. A document chunk is kept when its content-word lexical score is at least `knowledge.retrieval.min_lexical` (default `0.3`) or its cosine is at least `knowledge.retrieval.min_cosine` (default `0.58`); without embeddings it needs one content-word match. Question words (`what`, `is`, `the`) no longer count as a match for chunks, tables, metrics and plugins, and the combined search returns each hit's own score instead of rescaling every source to 0 to 1. Offline `agnes search --local` is not affected, because a pulled collection carries no server setting. Off: every candidate is returned, the weakest hit of a source reads 0.0 and the strongest 1.0 (#5272). |
| `mcp_passthrough_cap` | `features.mcp_passthrough_cap` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | A tool result from a registered MCP source larger than `mcp.passthrough_max_chars` (default 100,000 characters, minimum 1,000) is shortened, with a note saying so, before it reaches the chat model, on the direct MCP server and on the CLI bridge (`for_model`). A list keeps whole items with a count, anything else is cut as text. Off: results reach the model exactly as the source returned them (#4458). |
| `agent_artifact_reach` | `features.agent_artifact_reach` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | An agent profile reads and comments on every artifact its owner can reach (owned, shared through the artifact's own sharing, visible to everyone on the instance), at `read`; intersected with the caller of a shared agent (channels reach no artifacts), never an Admin short-circuit, never edit or publish on an artifact the agent did not publish itself. Off: only the artifacts the agent published and those named in its owner's artifact grants. Postgres only. Live: read on every request. |
| `maintainer_ops` | `features.maintainer_ops` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Aggregate operating numbers for the people who run the instance, readable without Admin: `agnes_ops_*` tables (LLM spend and errors, session outcomes, tool and action counts, extraction runs, issue counts, people counts, analysed-conversation outcomes, the memory loop) in a seeded `agnes-ops` data package, granted to a seeded `Maintainer` group that starts with no members. Mostly totals per day, plus lists of the most recent calls, sessions and failures with opaque ids: no account id, e-mail, prompt, message, title, body or query-text column. On an instance with one active person a day's numbers are that person's numbers, and text labels pass a short identifier-like filter, some of them reported by clients. Turning it off blocks queries at once, an admin included; the tables are unregistered only after the next restart. Turning it on needs a restart, because the package, group and grant are seeded at startup. Requires a Postgres-backed instance; on DuckDB the switch does nothing. The package and group an earlier run seeded stay and grant nothing while it is off. See [`RBAC.md`](RBAC.md#maintainer-ops-tables-the-agnes-ops-package). |
| `chat_data_overview` | `features.chat_data_overview` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Chat on the `kai-agent` provider gets a per-caller data overview (`.claude/rules/agnes_data.md`) and the semantic-model files in its workspace, and is told to plan from them instead of rediscovering the catalog every conversation. Off: unchanged. See `docs/cloud-chat.md` → *Data overview*. |
| `chat_user_memory` | `features.chat_user_memory` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Web chat on the `kai-agent` provider remembers its user between conversations: the agent saves a note with the `remember` tool automatically by default (each user can switch to being asked first, or turn memory off, on `/settings/memory`), and saved notes ship in the workspace as `.claude/rules/agnes_memory.md`. Requires a Postgres-backed instance and agent profiles. Off: saved notes are kept and unused. See `docs/cloud-chat.md` → *User memory*. |
| `personal_memory_capture` | `features.personal_memory_capture` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Session analysis proposes a note to a person from what they said about themselves, their work and the people they work with, with the conversation's date. Under the person's **Save automatically** setting a note is saved when a model check of the note alone (`personal_capture_gate`) finds a fact about the person, not an instruction and not a sensitive topic; any other answer, an error or a timeout, and every note under **Ask before saving**, leaves it waiting on the person's notes page (spec §5.4.1). A statement that notes the same web chat already wrote state in substance (`personal_capture_covered`, one model comparison) is not proposed again. A person who turned memory about themselves off gets none; only conversations the person typed are read (web chat and Slack direct messages, never uploaded Claude Code sessions, schedules, API keys or shared threads), and only those that arrived in the last 14 days. Requires `corporate_memory_v2`, `session_analysis` and `chat_user_memory`, and a Postgres-backed instance. Off: nothing is proposed; saved notes stay. See `docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md` §5.4. |
| `agent_memory_capture` | `features.agent_memory_capture` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | What session analysis finds people teaching a named agent in its conversation (web chat, the agent API, schedules, delegated runs) also becomes a note in that agent's notebook, shared to every caller once active. Under the agent's `auto` memory mode the note is saved when a model check of the note alone (`agent_capture_gate`) finds a fact about the work, not an instruction, not about a specific person and not sensitive; any other answer, an error or a timeout, and every note under `propose`, leaves it waiting for the owner. A note meant for everyone, with no personal data, still goes to the organisation's review, marked with the agent it came from; a narrower one goes only to review. The default agent's and uploaded sessions are unaffected, and an agent set to memory off keeps today's behaviour. Requires `corporate_memory_v2` and `agent_profiles`, and a Postgres-backed instance. Off: what people teach named agents goes only to the organisation's review, as before. See `docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md` §5.5. |
| `chat_durable_turns` | `features.chat_durable_turns` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Durable web chat turns (V15). Each user message gets a `chat_turns` row (owner, ownership generation, dispatch sandbox, execution lifecycle, transcript outcome, completion evidence) and each conversation a `chat_owner` row, so only one server runs a conversation and a server that loses its claim cannot dispatch. A turn lost to a restart or a lost server ends as `interrupted` with the partial output it had, and the abandoned sandbox is verified stopped (reusing the K1 teardown) before the conversation accepts input again; until then clients get `503 chat_turn_quiescing` and retry. The same switch makes **Stop** work without a socket (`POST /api/chat/sessions/{chat_id}/turns/cancel`): a stop request is recorded per turn, stays `requested` until completion is verified, and is escalated to a sandbox teardown only through the quiesce barrier. **With it on, a deploy ends running answers instead of pausing them**: the sandbox's process memory and any in-flight tool call are lost, files kept by harvest are kept, and nothing is replayed. Applies to conversations started after the save; Postgres only, DuckDB keeps today's behaviour. See `docs/cloud-chat.md` → *Durable turns*. |
| `chat_pdf_conversion` | `features.chat_pdf_conversion` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `true` | yes | Fallback for a chat upload the agent cannot read: a Word, PowerPoint, OpenDocument or RTF file is rendered to a PDF by a background job next to the original, and its text reaches the agent in a following message. The original is never changed; a document whose markup is over the size limit is refused. Requires a Postgres-backed instance and LibreOffice. Off: the plain note that the document could not be read. |
| `chat_stream_block_sealing` | `features.chat_stream_block_sealing` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `true` | yes | How the web chat paints a streaming answer. **On by default**: a markdown block that has closed (block structure ends at a blank line outside a code fence) is rendered once and kept, and each render tick re-renders only the open tail — linear parse work for a long answer, and the finished part of the bubble is never rebuilt (#2951). Off restores the pre-existing painter, which handed the whole accumulated answer to the markdown renderer on every tick and replaced every node of the bubble (quadratic in the answer's length); it is a kill switch for a streamed answer that renders wrongly under sealing. Both paths use the same sanitizing renderer (`renderMarkdownSafe`) and the finished bubble is always repainted whole at the end of the turn, so the switch changes *when* a block is painted, never what. Stamped on `<body data-stream-block-sealing>` by the `/chat` route and read by `chat.js` per render, so a flip reaches every chat opened after the save without a restart; a tab that is already open keeps the painter it loaded with until it reloads. Gate: `web/gates/chat-stream.spec.ts`, a ratchet on parse amplification and DOM churn whose bounds only move down. |
| `web_journey_metrics` | `features.web_journey_metrics` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `true` | yes | Whether the web chat measures four client-side journeys (`chat_load`, `chat_new`, `chat_open`, `chat_first_token`) and posts their timings (duration, long-task count/time, layout shift; no content, no user id) to `POST /api/telemetry/web-journeys` (#2951). On by default. The `/chat` route stamps the effective value as `data-web-journey-metrics`, gated by BOTH this switch and the app-state backend being Postgres — the ingest route and its storage are PG-only (A3) — so the JS sends nothing on a DuckDB instance even with the switch on. Off hides the client-side measurement only; an admin still reads the aggregated p50/p75/p95 at `GET /api/admin/telemetry/web-journeys` (`agnes admin telemetry web-journeys`). A flip reaches every chat opened after the save without a restart; a tab already open keeps the value it loaded with until it reloads. |
| `onboarding` | `features.onboarding_enabled` | `AGNES_ONBOARDING_ENABLED` | `true` | yes | The unattended ANALYST onboarding layer: the three guided coach-mark tours (the welcome walkthrough on `/chat`, the `/agents` and Connect cards) plus the analyst checklist card in the rail foot, its popover, its replay control and the profile menu's "Start over onboarding" entry. **On by default** — a kill switch for an existing surface, not a new feature, so an upgrade changes nothing. Enforced in one place per layer: `tour.js`'s three exported entry points (`launchTour` / `autoLaunchTour` / `resumePendingTour`) and `chat_onboarding.js`'s `renderJourneyPanel` / `mountJourneyPanel`, both reading `window._agOnboardingEnabled` as stamped by `_app_scripts.html` — undefined means ON, only an explicit `false` disables. Hides UI only: `/api/chat/journey` keeps serving and keeps recording steps, so turning it back on resumes every user where they were. NOT covered, deliberately: the ADMIN setup chain (a different rail card — an operator keeps their own setup progress), the chat's greeting, and the empty-Stack question that recommends data packages. |
| `named_browse_destinations` | `instance.named_browse_destinations` | `AGNES_NAMED_BROWSE_DESTINATIONS` | `false` | yes | Named browse destinations instead of one Library: the rail draws Marketplace (`/marketplace`, Verified / Community tabs), Data packages (`/data-packages`, with recipes and the Definitions strip), Memory (`/memory`) and Activity center (`/me/activity`) as their own pages, and the Library keeps files, agent outputs, collections and hosted apps. The rail is flat under it (the conversation list moves to `/chats`); old Library query-string links and the retired `/catalog`, `/corporate-memory`, `/marketplace` routes redirect to the owning page; the welcome tour and checklist describe the new rail. Live, admin-editable, off by default — off, the rail and `/library` render exactly as before. Wins over `rail_library_bands` when both are on. |
| `activity_leaderboard` | `instance.activity_leaderboard` | `AGNES_ACTIVITY_LEADERBOARD` | `false` | yes | Opt-in community section on the Activity center (`/me/activity`): a top-10 by tokens used (then prompts, then active days) plus per-team tokens and participation, instance-wide (every team, not just the reader's). Teams are the instance's groups, or each person's unit from the imported directory (`agnes admin directory import`, Postgres only) when the setting `instance.activity_leaderboard_teams` is `directory` and the `directory` switch is on. With the rollout switch `activity_skills` on as well, it adds a Skills section: the top 10 skills by invocations with their author (store publisher; plugin author, else marketplace name, for git marketplaces; `Unknown` when untraceable) and distinct users, plus new and updated store items and git-marketplace plugins per week with a top-contributors table (a plugin is new in the week a sync first saw it and updated in each week a sync observes a version change; every observed change is retained across cache removal/re-add. The first sync after history tracking starts is an import and is not counted; no historical dates are backfilled; Postgres only). Shows other people's display names, team labels and counts — never emails, session ids or prompt text — so each render is audited as `usage.leaderboard_view`. Live, admin-editable, off by default. Independent of `named_browse_destinations`. |
| `activity_leaderboard_teams` | `instance.activity_leaderboard_teams` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `groups` | yes | Where the opt-in leaderboard takes its team labels and Teams panel from: `groups` (the instance's groups) or `directory` (each person's unit from the directory an admin imported with `agnes admin directory import`; people it does not know are shown as "Not in the directory"). While the `directory` switch is off, or on an instance without a Postgres app-state backend, `directory` falls back to groups. Live, read on every render. |
| `directory` | `features.directory` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Rollout switch for the directory: admins import where people sit in the company (`PUT /api/admin/directory/sources/{source}`, `agnes admin directory import`) and everyone signed in reads one person's card or one unit (`GET /api/directory/person`, `GET /api/directory/unit`, `agnes directory person|unit`, MCP tools `directory_person` and `directory_unit`). Off: those routes answer `409 directory_disabled` (the CLI prints it), the two MCP tools are hidden from `tools/list`, and the leaderboard takes its teams from groups even when `instance.activity_leaderboard_teams` is `directory`; rows already imported stay stored. Postgres only. Live, read on every request. |
| `activity_skills` | `features.activity_skills` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Rollout switch for the Skills section of the Activity center (`/me/activity`), which renders only while `activity_leaderboard` is on too: the top 10 skills by invocations with their author and distinct users, plus new and updated store items and git-marketplace plugins per week with a top-contributors table. Off: `GET /api/me/stats/summary` answers `skills: null` and the page renders no Skills section. Live, read on every render. |
| `telemetry_session_download` | `features.telemetry_session_download` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Download in `/me/activity` for a session received over telemetry, which has no uploaded file: `/profile/sessions/<file>` rebuilds it as JSONL from its stored events (`src/session_telemetry/stored.py`) and serves it only to its owner; anyone else gets 404. Off: telemetry rows carry no `download_url` and the route serves uploaded files only. Live, read per request. Needs a Postgres-backed instance; on DuckDB there are no stored sessions and the fallback answers 404. |
| `guardrails` | `guardrails.enabled` | `AGNES_GUARDRAILS_ENABLED` | `true` | yes | Grandfathered. Env override added in #1022 (new, additive). |
| `chat` | `chat.enabled` | `AGNES_CHAT_ENABLED` | `false` | yes | New feature — off by default. |
| `chat_provider` | `chat.provider` | `AGNES_CHAT_PROVIDER` | `kai-agent` | yes (applies after restart) | Which engine runs web/Slack chat sessions: `kai-agent` (the embedded kai-agent turn engine, the default — see docs/cloud-chat.md) or `docker` (self-hosted container per session). Resolved by `load_chat_config` (env > instance.yaml > default) at boot; every provider rides deployment-provisioned backing (kai-agent sidecar + `KAI_HOST_JWT_SECRET`, or the apps-runner sidecar), and app/main.py's boot gates refuse a provider whose backing is absent, loudly. Pin it in infrastructure via the customer-instance module's per-VM `chat_provider` field (`AGNES_CHAT_PROVIDER`) so a fresh data disk boots into the right engine. |
| `chat_approvals` | `chat.approvals_enabled` | `AGNES_CHAT_APPROVALS_ENABLED` | `true` | yes | Operator kill-switch for interactive approval prompts. Off denies ask-flagged tool calls instantly instead of waiting for a human. |
| `chat_bootstrap_marketplace` | `chat.bootstrap_marketplace` | `AGNES_CHAT_BOOTSTRAP_MARKETPLACE` | `true` | yes (applies after restart) | Deliver the caller's RBAC-filtered marketplace PLUGINS into chat sessions — skills, agents, slash commands, hooks and MCP servers, not just skills. Agnes ships the marketplace from the server: on `docker` the sandbox's own CLI installs real plugins from it offline; on `kai-agent` (whose sandbox Agnes never enters) the components ride the workspace tarball as project files. ON by default since 0.87.1: with it off the composer's slash menu still listed those skills while nothing delivered them, so picking one answered "Unknown command" (#1552). Turning it off now also removes them from the menu — the menu never offers what nothing delivers. See docs/cloud-chat.md → *Marketplace plugins in a chat session* for the per-component invocation tokens, which differ between the two shapes. |
| `chat_broker_admin_reads` | `chat.broker_admin_reads` | `AGNES_CHAT_BROKER_ADMIN_READS` | `true` | yes (live — read per request) | Replay read-only (GET/HEAD) admin API routes through the chat secret broker, so `agnes admin list-users`/`list-tables`/… work inside a chat sandbox. The replay runs under the session user's own identity and the route's live `require_admin` still decides — non-admin users and agent principals get the route's own 403 regardless, so the switch only widens what an actual admin's interactive session may read. Every other replay runs with admin authority closed (the `admin_gate_closed` claim), so this switch is the only admin authority a sandbox ever exercises. Admin MUTATIONS are always refused from sandboxes (403 `admin_mutations_require_interactive_auth`), independent of this switch. Each replayed admin read writes `broker_admin_read_replayed` under the person behind the session once the route has answered (`params.status`, and `denied` when the route refused it). Every audit row the replayed route writes carries `client_kind` `broker` and `params.broker_session_id` (the chat session), and the broker's own replay and refusal rows carry `client_kind` `broker` and `params.session_id`, so a sandbox read is told apart from the admin's own click. Unlike the other `chat.*` flags this one is NOT resolved by `load_chat_config` at boot; `app/api/broker.py` reads it live per request, so flipping it needs no restart. |
| `chat_foundation_mcp_enabled` | `chat.foundation_mcp_enabled` | — (no environment override; the overlay and `instance.yaml` are the only sources) | `true` | yes (live — read per broker request and per session spawn) | Lets the docker chat sandbox reach the HTTP foundation MCP tools as server `agnes-foundation` (see `docs/adr/0012-native-sandbox-foundation-mcp.md`). Off: new sessions get no `foundation_mcp` ticket and no `agnes-foundation` server, and `POST /api/broker/agnes-foundation` answers 404 `foundation_mcp_disabled` for sessions already running; the stdio `agnes` server is unaffected. |
| `session_analysis` | `session_analysis.enabled` | `AGNES_SESSION_ANALYSIS_ENABLED` | `false` | yes (live — the scheduler follows within about a minute) | On-instance conversation facet extraction (`/admin/session-analysis`). Costs one LLM call per conversation — off by default. Postgres-only; see [`session-analysis.md`](session-analysis.md). |
| `data_apps` | `data_apps.enabled` | `AGNES_DATA_APPS_ENABLED` | `false` | no — apps_runner sidecar needs the `apps` Compose profile | New feature — off by default. |
| `data_apps_allow_same_origin` | `data_apps.allow_same_origin` | `AGNES_DATA_APPS_ALLOW_SAME_ORIGIN` | `false` | no — deliberate security lock: a deployment decision, set in instance.yaml/env, not a live panel toggle | Serve hosted data apps on the MAIN origin (same origin as the Agnes `/api`) for ALL apps and callers. Off by default: a hosted app runs user-authored JS, and same-origin that JS shares the viewer's session and can read `/api` — no response header closes a same-origin read, so the supported isolation is `data_apps.subdomain_base` (per-app origins). Requests arriving on a data-app subdomain are always served regardless of this flag, and the in-chat preview works without it via its per-app `data-app-preview:<slug>` token. Turn on only when every app author is trusted with every viewer's session. See `docs/architecture.md#hosted-data-apps`. |
| `artifacts` | `artifacts.enabled` | `AGNES_ARTIFACTS_ENABLED` | `false` | no — needs `artifacts.host` + `artifacts.object_store.bucket`, restart | Artifacts feature (spec 2026-09-15). Off, nothing of it is offered: the built-in `artifact-publisher` plugin and its skills are not served (my stack, `/marketplace.zip`, chat skills), `tools/list` hides every `artifact_*`, `design_system_*` and `admin_artifacts_*` tool (`_FEATURE_GATED_TOOL_GROUPS`), the chat `+` menu has no Artifact entry, `/artifacts*` and `/me/artifact-watches` redirect home, every `/api/artifacts*`, `/api/me/artifact-watch*` and `/api/design-systems*` route answers `404 artifacts_disabled`, the reader host answers 404 for every path except its health check, and chat refuses an attached artifact. Each gate reads the switch on every call. |
| `library_show_unverified_trust` | `library.show_unverified_trust` | `AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST` | `true` | yes | 'Community' trust marker for unverified Store items in the Library, so every row states its provenance (Organization / Verified / Community) and none is left silently unlabelled. On by default: the whole trust vocabulary is gated to the paper theme, so upgrade parity for a default blue instance comes from that gate, not from this flag. Set `false` for the older reading, where an unverified item is marked by the ABSENCE of a marker. |
| `nav_style` | `instance.nav_style` | `AGNES_NAV_STYLE` | `rail` | yes | Where the navigation sits: `rail` (default, the left column) or `topbar` (the same destinations as a 56px horizontal bar). One presentation of one navigation, not a second chrome — template, markup and scripts are shared, and a guard test fails if a rail zone has no declared placement in the bar. In the bar, Chats, Agents and the connect link fold behind a … menu; below 1024px the rail's mobile behaviour applies either way. A separate axis from the retired `ui_layout`. |
| `stack_auto_membership` | `features.stack_auto_membership` | `AGNES_STACK_AUTO_MEMBERSHIP` | `true` | yes | Stack membership mode. On (the default since Wave 0, 2026-08 — `experience` is always `redesign` now): auto-membership — every granted resource is in the caller's stack immediately; subscribe/unsubscribe only control the downloaded local copy, and `agnes pull` manifests list granted-but-unsubscribed tables as `server_only`. Off: the classic subscribe model — required plus subscribed grants — with the grant-downgrade subscription fan-out, exactly the pre-redesign behavior; still fully supported, and an explicit `false` always wins over the default. Flipping OFF after running ON: users lose visibility of granted-but-unsubscribed resources until they subscribe (no data loss — subscriptions are interpreted, never rewritten); flipping ON later only widens visibility. |
| `agent_job_durable_runs` | `features.agent_job_durable_runs` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Agent runs — `POST /api/v1/agents/{slug}/responses` (sync and background), schedules, webhook triggers and artifact watches — are created as durable `agent_run` jobs (job, binding and run in one transaction). A gateway-colocated worker starts the turn and hands the job to the gateway hosting the session, which completes it when the turn ends; a sync call waits on that job up to its `timeout_s` and otherwise answers `202 {job_id, run_id}` for the same job. Off: every producer keeps the `agent_response` path byte for byte. Live, read per request. Fails clean, never with a 500: on a DuckDB app-state instance or with chat off the producers keep the existing path; with no gateway-colocated worker running the `agent` lane the job stays queued exactly as an `agent_response` job would. Turn on only after every gateway and worker on the instance runs a release that consumes `agent_run` jobs. Design: `docs/superpowers/specs/2026-10-06-agent-job-completion-design.md`. |
| `agent_run_cancel` | `features.agent_run_cancel` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Lets the person who started an agent run, the agent's owner for runs under the owner's own permissions, and an Admin request a stop of the run by its id: `POST /api/v1/agent-runs/{run_id}/cancel`, `agnes agent run cancel <run_id>`, MCP `agent_run_cancel`. Anyone else, and any agent credential, gets a uniform `404`. A stop is reported `stopped` only on evidence (never dispatched, the runner's own end of the turn, or a provider-verified teardown); a dispatched run answers `202 requested` until then and may stay there on a provider that cannot verify termination. Off: the three surfaces answer `409 feature_disabled`. Live, read per request. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries the cancellation core (#3826). |
| `report_actions` | `features.report_actions_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Report actions: a published report version may declare actions (`actions` on publish, `agnes artifact update --actions FILE`), each pinning an agent profile and a task whose `{alias}` placeholders are filled from the reader's own server-held results. A reader prepares an action (the exact task and their own numbers, frozen as a private preview) and opens it in a chat: an ordinary conversation with the pinned agent whose composer is pre-filled with the task, sent only when the reader presses Send. Nothing runs on its own; the old confirm and approval routes answer `410 report_action_execution_retired` whatever the switch says. Off: declaring actions and every action route answer `409 feature_disabled`. Live, read per request. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries it. |
| `personal_artifact_agent` | `features.personal_artifact_agent_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Personal artifact agent: artifact changes are recorded as events in the same transaction as the change, and each person keeps a follow list filled automatically from what they create, publish, comment on, are mentioned in or are shared (opening an artifact follows it for 14 days). Per person, automatic following can be turned off. Each person's personal agent wakes on their events in a worker job, judges relevance with a cheap model and tells them in Agnes only when something matters (settings under `personal_agent`, USD 2 per person per month by default). Off: no events are recorded, no follows are created, no agent is provisioned or woken and the follow routes answer `409 personal_artifact_agent_disabled`. On: `personal_agent.include_groups`, `exclude_groups` and `group_precedence` narrow who gets it by group (empty lists = everyone); a person it is not offered to gets `409 personal_artifact_agent_not_available`. Settings under `artifacts.follows` (`max_per_user`, `open_expiry_days`, `backfill_days`, `events_retention_days`, `feed_scan_limit`) are editable in `/admin/server-config`. Live, read per call. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every API process and worker runs a release that carries it. |
| `personal_agent_digest` | `features.personal_agent_digest_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `true` | yes | Daily digest of the personal artifact agent: once a day, at each person's local digest time (default 08:00 in their time zone, UTC until they set one), the changes the agent parked and a count of those it judged unimportant arrive as one Agnes notification linking to `/me/personal-agent`; the page rechecks access on every read. No model call and no budget are involved. Off: no digest is composed or delivered and parked items wait for it to come back. Only has an effect while `personal_artifact_agent` is on. Live, read per call. Postgres only (`501` on a DuckDB app-state instance). |
| `agent_conversations` | `features.agent_conversations_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Agent conversations: each person has one main conversation per agent (`/api/v1/agents/{agent_id}/conversation`, `agnes chat <agent>`) that keeps its full history, is private to its owner and renews its sandbox between turns when a runtime limit is reached. Off: every agent chat is a new session as before and the conversation routes answer `409 agent_conversations_disabled`. Live, read per call. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries it. |
| `agent_topics` | `features.agent_topics_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Agent topics: besides the main conversation a person keeps several topics with an agent (`/api/v1/agents/{agent_id}/topics`, `agnes chat topics`), each with its own history and unread mark, and the agent can post into a topic or open one with its `post_to_conversation` tool, also from schedules, triggers and delegation. Closed topics are hidden and never written to. Needs `agent_conversations`. Off: topic routes answer `409 agent_topics_disabled`, existing topics are hidden and refuse writes, and the tool is not offered to new sessions. Limits `agent_conversations.max_open_topics_per_agent` and `agent_conversations.max_posts_per_run` (`/admin/server-config`). Live, read per call. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries it. |
| `agent_panel` | `features.agent_panel_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Agent panel: the side panel that shows one agent (role, reach, owner, schedules, standing instructions), opened from the agent's name in a conversation and from the menu of an agent's card on `/agents`, plus `GET /api/v1/agents/{agent_id}/panel`. Needs `agent_profiles`. Off (the default): no opener is rendered in the chat header, the agent card menu or a channel header, the panel bundle is not loaded and the route answers `404 agent_panel_disabled`. Live, read per call. |
| `autonomous_agent` | `features.autonomous_agent_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Autonomous agent: an agent's owner (an admin only for the system agents an admin may manage) pauses and resumes an agent (`POST /api/v1/agents/{agent_id}/pause` and `/resume`, `agnes agent pause <agent>`, `agnes agent resume <agent>`). A paused agent starts no schedule, run, chat turn, delegation or voice call, its queued runs never start, its running runs are stopped and its LLM and repository calls are refused. A message an unattended agent run (schedule or trigger) posts with `post_to_conversation` also sends its owner one Slack direct message per run and conversation, carrying only the conversation title and a link, when Slack is set up and the person linked it. A failed send is retried once, then a note appears in the conversation; with Slack missing or unlinked the note says the person was notified in Agnes only. An unattended run can keep one task per subject (`task_continue`, `post_to_conversation` with `final`): the owner lists, cancels and retries tasks (`agnes agent task`), a per-minute sweep starts queued tasks and retries a run that failed with a confirmed outcome up to `autonomous_agent.task_max_attempts` times, `autonomous_agent.task_retry_after_minutes` apart. A task can ask one of its agent's contacts a question (`ask_contact`, owner-managed contact list `agnes agent contact`): the task waits, the person answers (`agnes agent question answer`), and the question is reminded after `autonomous_agent.question_reminder_working_days` (default 1) and expires after `autonomous_agent.question_expiry_working_days` (default 3) working days in the person's time zone, when the owner is told and the task continues without the answer. Needs `agent_conversations`, `agent_topics` and `agent_job_durable_runs`. Off (the default): `pause` answers `409 autonomous_agent_disabled`; a pause that already exists stays in force and `resume` still works; no Slack message is sent and pending ones wait, no new task starts (listing and cancelling tasks still work). Live, read per call. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries it. |
| `chat_channels` | `features.chat_channels_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Chat Channels: a team keeps one conversation space with one shared agent (`/api/v1/chat-channels`, `agnes channel`, the channel view at `/chat?channel=<id>`, `/channels/new` and a channel's settings page), several lasting threads, and the agent answers only when a member who may run it @mentions it. The agent uses only the data every member may read, declared once when the channel is created; an answer appears once it is finished and has been checked against the current members, and whoever @mentions the agent pays for it. No memory, standing instructions or agent writes in channels. An agent takes part only when its owner allows it (`PUT /api/v1/agents/{slug}/allow-in-channels`). Needs `agent_conversations`. Off: every channel route answers `404 chat_channels_disabled`, running channel turns are cancelled and nothing is deleted. Limits `chat_channels.max_members`, `max_open_threads`, `turn_lease_seconds`, `message_max_chars` and `max_scope_items` (`/admin/server-config`). Live, read per call. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries it. |
| `standing_instructions` | `features.standing_instructions_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Standing instructions: lasting preferences a person gives an agent (`/api/v1/agents/{agent_id}/standing-instructions`, `agnes agent instructions`), kept per person and agent, applied in every run of that agent for that person (chat on both engines, schedules, triggers, Run now, delegation, personal artifact agent wakes) and shown and edited in Agnes. An agent records one the moment the person says it in a chat the person types (`remember_standing_instruction`, or `/remember <text>` without a model); the agent tells the person what it kept. The agent's owner may share their own with everyone who uses the agent. Private instructions reach only runs whose audience is that person; Slack threads and co-sessions get the owner's shared ones. Personal artifact agent rules are copied in on the first read after turning it on; while on, the rule routes and tools refuse changes. Off: nothing is recorded or applied and personal artifact agent rules work as before. Limits `standing_instructions.max_count`, `standing_instructions.max_chars` and the reading model `standing_instructions.model` (`/admin/server-config`). Live, read per call. Postgres only (`501` on a DuckDB app-state instance). Turn on only after every gateway, API process and worker runs a release that carries it. |
| `personal_agent_group_precedence` | `personal_agent.group_precedence` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `exclude` | yes | Which list wins for a person in both `personal_agent.include_groups` and `personal_agent.exclude_groups`: `exclude` (default) keeps them out of the personal artifact agent; `include` lets membership of an include group override the exclusion. An empty include list never overrides an exclusion. Live, read per call. |
| `claude_http_mcp` | `features.claude_http_mcp` | `AGNES_CLAUDE_HTTP_MCP` | `false` | yes | Register the hosted HTTP MCP server (`agnes_server`) in Claude Code next to the local stdio server when the CLI converges the user-scope layer. Off: Claude Code keeps the local stdio server only, as before. Codex is unaffected by this switch. Advertised to the CLI as the `claude-http-mcp` token of the `X-Agnes-Accepts` header. |
| `mcp_fast_start_windows` | `features.mcp_fast_start_windows` | `AGNES_MCP_FAST_START_WINDOWS` | `false` | yes | Let `agnes mcp` on Windows start the stdio MCP server before the rest of the CLI loads (the fast path macOS and Linux always use). Off until verified on Windows: the fast path skips the console UTF-8 setup the full CLI performs. Advertised to the CLI as the `mcp-fast-start-windows` token of the `X-Agnes-Accepts` header. |
| `mcp_query_param_token` | `mcp.allow_query_param_token` | `AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN` | `false` | yes | **Off by default since the #1656 audit follow-up** (was grandfathered on). Accepts the MCP bearer token as `?token=` on SSE GET for a header-incapable client; the token then appears in every request log when used (CWE-598). With it off, a `?token=`-only request is refused exactly like a missing credential (401 `no_token`). Turn on only for a documented client that genuinely cannot send the `Authorization` header — every connection snippet Agnes hands out is header-based already. Agnes's flag parser treats every unrecognized string as truthy (only `false`/`off`/`no`/`0` disable it), so verify the flag's `effective` value via `/admin/server-config` after any explicit change. |
| `kai_broker_mcp_enabled` | `kai.broker_mcp_enabled` | `KAI_BROKER_MCP_ENABLED` | `false` | no | Lets the embedded kai-agent turn engine's sandbox reach this instance's own MCP server, by issuing the `kai_mcp` ticket scope alongside `llm`. Off by default: the engine registers no host MCP server and runs on its built-in tools only. On, the agent gets the CALLER's tool surface — resolved through a short-lived `mcp-oauth` access token minted for that user, so it follows their stack and grants and never inherits an admin's catalog. Not admin-editable: it is only meaningful on an instance that embeds the engine at all, which is gated on the `KAI_HOST_JWT_SECRET` deployment secret — a dependency the settings panel cannot satisfy. |
| `mcp_source_url_strict` | `mcp.source_url_strict` | `AGNES_MCP_SOURCE_URL_STRICT` | `false` | yes | Holds a registered MCP source's own url to the same bar as its OAuth endpoints (https, public address). Off by default, which is **not** unguarded: the baseline always refuses link-local / metadata / multicast / reserved addresses and cleartext http to a public one. The default only permits a source on an *internal* address — an organization's own tool server, a developer's localhost — because those are ordinary deployments. Turn on for instances that talk only to third-party MCP services; it makes an intranet source unconfigurable, hence opt-in. |
| `library_auto_share_admin_uploads` | `library.auto_share_admin_uploads` | `AGNES_LIBRARY_AUTO_SHARE_ADMIN_UPLOADS` | `false` | yes | Auto-share collections an ADMIN creates in the Library to the `Everyone` group at creation, so admin uploads are workspace-visible — Library, the chat agent's collection tools, and `agnes pull` knowledge artifacts — with no manual share step. Writes an ordinary revocable Everyone grant (visible in `/admin/access`, removable per collection in the Share dialog). Off by default so an upgrade never changes who sees data. Scope is the Library/API creation path only: non-admin uploads and chat file drops stay private. |
| `rail_library_bands` | `library.rail_bands` | `AGNES_RAIL_LIBRARY_BANDS` | `false` | yes | Draw Marketplace, Data Packages and Memory as their own rows beside Library in the rail (`.rail-nav-bottom`), instead of leaving them reachable only via the Library page's own section tabs or a bookmarked query string. Off by default: the three sections stay live at `/library?scope=available`, `?section=data_package` and `?section=memory_domain`, and the Library row highlights for all three while their own rows are hidden — nothing is deleted, only the rail entry points. Same rendering regardless of `nav_style` (rail column or topbar). |
| `keboola_token_header` | `auth.keboola.allow_token_header` | `AGNES_KEBOOLA_ALLOW_TOKEN_HEADER` | `false` | yes | Accept a Keboola Storage API token in the X-StorageApi-Token header as API authentication (a master token for the bound project; on a wildcard multi-project instance — `project_id` `"*"`/unset with `multi_project_mode` select/auto — from any project on the stack; existing users only). Off by default: a plain Storage token carries no interactive factor, so enabling this bypasses any MFA/SSO the organization enforces on web logins, and it grants the mapped user's full Agnes authority (PAT-equivalent) — including admin mutation endpoints if that user is an admin; the narrowing is on the data-read surface, not the admin gate. Credential-minting endpoints (PAT/MCP/agent/data-app) stay blocked. |
| `sso_group_sync` | `auth.sso.group_sync_enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Mirror the signed-in user's Entra ID group memberships into `user_group_members` (`source='microsoft_sync'`, groups keyed `entra:<object-id>`) on every sign-in through the external SSO provider's Microsoft Entra ID preset — the same Graph `transitiveMemberOf` walk as `microsoft_group_sync`, behind its own switch because the SSO tenant is usually a different organization with its own admin consent. Live: `/auth/sso/login` adds the delegated Graph permission `GroupMember.Read.All` to the requested scope on the next sign-in, no restart. The customer's Entra admin must grant that permission first, or Entra refuses the sign-in (see `docs/auth-sso-entra.md`). Fail-soft: a Graph error or empty result leaves memberships untouched. `AGNES_MICROSOFT_GROUP_PREFIX` does not apply. No effect on the Okta and generic presets. |
| `microsoft_group_sync` | `auth.microsoft.group_sync_enabled` | `AGNES_MICROSOFT_GROUP_SYNC_ENABLED` | `false` | yes | Mirror the signed-in user's Entra ID group memberships (Microsoft Graph `GET /me/transitiveMemberOf/microsoft.graph.group`) into `user_group_members` (`source='microsoft_sync'`) on every Microsoft sign-in — the group-sync counterpart of `google_sync`. Groups are keyed `entra:<object-id>`, the SAME key the SharePoint ACL mirror uses for the same Entra group. New feature — off by default: turning it on also widens the OAuth consent scope requested at `/auth/microsoft/login` to the delegated Graph permission `GroupMember.Read.All`, which needs its own admin-consent grant in the Entra app registration (see `docs/auth-microsoft-oauth.md`) and only takes effect after a restart — the sync gate itself is read live, so a stale token scope degrades to a fail-soft no-op rather than a login failure. `AGNES_MICROSOFT_GROUP_PREFIX` (env-only, no `instance.yaml` key — mirrors `AGNES_GOOGLE_GROUP_PREFIX`) narrows which fetched groups are mirrored / required to sign in. |
| `keboola_multi_project_mode` | `auth.keboola.multi_project_mode` | `AGNES_KEBOOLA_MULTI_PROJECT_MODE` | `disabled` | yes | What a Keboola OAuth sign-in does with the OTHER projects the user can reach. `disabled` (default): the single-project login only — gated on `auth.keboola.project_id`, nothing provisioned (a `single` value from older configs falls back here, same behavior). `select`: Agnes discovers the user's projects at login (`/v1/auth/token/introspect` on the OAuth host, narrowed by `allowed_roles`) and stashes the list, vault-encrypted with a 15-minute TTL, for a user-driven import via `/api/auth/keboola/projects`. `auto`: trusted auto-provisioning — on every login each allowed project gets a project-scoped PAT (minted via `/v1/auth/pat/exchange`, writable for `admin` role, read-only otherwise) vaulted as its connection's storage token (master slot too when it verifies as a master token, which is what the semantic-layer sync enumerates), a `source_connections` row per `(stack_url, project_id)`, chat tools, and `kbc-<project>-<role>` group membership synced (`source='keboola_sync'` rows only — lost upstream access removes membership; group `tool_grants` stay, membership is the revocation lever). Requires `AGNES_VAULT_KEY`. With `auth.keboola.project_id: "*"` (or unset) the login gate widens to "reaches ≥1 allowed-role project" — in BOTH active modes, and when `allow_token_header` is also on, the `X-StorageApi-Token` API-auth binding widens with it (an existing user's master token from any project on the stack authenticates); a concrete `project_id` keeps the single-project gate and narrows discovery to it. **Wildcard on a shared stack:** a Keboola role is per-project — every user is `admin` of their own project — so on a multi-tenant stack the wildcard admits ANY user of the stack no matter what `allowed_roles` says (it narrows which of a user's projects take part, never which organization signs in); reserve `"*"` for dedicated single-organization stacks and pin a concrete `project_id` on shared ones. Auto-provisioning never overwrites a credential a human stored — it rotates only rows it created for the same user (`config.user_email`), and fills empty slots. |
| `mcp_session_pool` | `mcp.session_pool` | `AGNES_MCP_SESSION_POOL` | `true` | yes | Keeps a **stdio** MCP server's process warm between tool calls instead of starting one per call — the upstream's own import tree costs ~6 s every time, so an agent reaching for five tools spent half a minute in startup. On by default as a **deliberate, documented exception** to the default-off posture: that rule is for new user-visible features, and this adds no surface — same tool calls, faster — while the flag exists as its kill switch (same family as `chat_approvals`); default-off would keep every upgraded instance on the ~6 s-per-call path unless each operator discovered the flag. The trade: reuse is a semantic change for an upstream that keeps per-process state — that upstream is exactly what the switch is for. Read per call, so a save applies to the next tool call; already-warm sessions age out on their own. Turn off for a process per call: the debugging shape, and the answer for an upstream that cannot survive being reused. `http`/`sse` sources are unaffected — they have no spawn to amortize. Four process-level tuning knobs sit beside it and are deliberately **not** registry switches: `AGNES_MCP_SESSION_IDLE_S` (default `180`, how long an unused session is kept), `AGNES_MCP_SESSION_POOL_MAX` (default `8`, live sessions per process), `AGNES_MCP_SESSION_SPAWN_TIMEOUT_S` (default `60`, how long a starting server may take to answer `initialize` before the half-started process is cancelled and the next call spawns fresh; `0` disables), and `AGNES_MCP_SESSION_CALL_TIMEOUT_S` (default `300`, ceiling on one pooled tool call — calls on a warm session are serialized, so past it the call errors, the session is closed, and callers queued behind it get a clear busy error instead of waiting forever; `0` disables both bounds). They gate nothing on or off, they are read once at import — so a live save would display a value the running process is not using — and their unit is a latency/lifetime trade-off per deployment rather than a product decision. Set them in the environment and restart. A non-numeric or non-finite value falls back to the default with a warning rather than failing the connector at import. |
| `mcp_connector_ui` | `mcp.connector_ui_enabled` | `AGNES_MCP_CONNECTOR_UI_ENABLED` | `true` | yes | User-facing MCP connector surface: the `/me/ai-connector` and `/mcp-connect` install-instruction pages, the MCP tab of `/how-it-works#connect`, and their nav / command-palette entries. On by default (current behavior unchanged). Turn off on a VPN/intranet-only instance where cloud-side MCP clients (e.g. a hosted connector resolved from outside the network) can never reach the endpoint — so users are not shown a setup path that cannot work for them. Hides UI ONLY: the MCP protocol endpoints (`/api/mcp/http`, `/api/mcp/sse`) keep serving in-network clients regardless of this flag. |
| `metric_governance` | `features.metric_governance_enabled` | — (no environment override; changed live in `/admin/server-config`) | `false` | yes | Metric governance: metric approvals and owners, the Metrics catalog (`/metric-catalog`), and verified numbers from metrics in Artifacts (and the certified queries and requests that will join them). Off by default, read live. Off: `/metric-catalog` and `/metric-catalog/<id>` answer 404 and the rail entry is hidden; `/api/metric-approvals/*` and `/api/admin/metric-owners/*` answer `404 feature_disabled`; `GET /api/metrics` and `GET /api/metrics/{id}` carry no `approval` or `capabilities`; `agnes admin metrics owner\|approve\|revoke\|approval-preview` say the feature is off; publishing a `metric` entry in `queries.json` is refused with `422 feature_disabled`, existing ones are served as `unverified` (reason `feature_disabled`) and `/p/{share}/numbers` answers 404; and the `All metrics` tab of `/semantic-layer` is the list again, with registry and citation links pointing at it. |
| `agnes_features` | `features.agnes_features` | — (no environment override; changed live in `/admin/server-config`) | `false` | yes | Agnes features: the product pages that explain what Agnes can do (`/features`, `/features/<page>`), the timeline of what is new (`/features/whats-new`) and their read-only API (`/api/agnes-features`, `/api/agnes-features/news`, `/api/agnes-features/{slug}`). Off by default, read live. Off: the API answers `404 feature_disabled`, the pages answer 404, `/api/me` reports `can_agnes_features: false`, and the Help menu keeps pointing at the documentation and `/whats-new`. `/whats-new`, `/api/whats-new` and `agnes changelog` (the formal changelog) are not affected either way. |
| `desktop_app_download` | `features.desktop_app_download` | — (no environment override; changed live in `/admin/server-config`) | `false` | yes | macOS app download: signed-in people (a browser session or their own personal access token) can download the prebuilt Agnes app for macOS that ships inside this image — Apple Silicon, Intel and light packages, macOS 14 or later, not Developer ID signed or notarized — from the **macOS app** block on `/how-it-works#cli`, `agnes desktop download` and `GET /api/desktop/macos/latest` (metadata) + `GET /desktop/macos/{sha256}/{filename}` (a zip, only for a digest and file name pair of the build this image carries). Off by default, read live. Off: the block is hidden and both routes answer `404 desktop_app_download_disabled`. On, with an image built without the app (a local or source build, or an official build whose macOS job failed): the metadata reports `available: false` and the download answers `404 desktop_app_unavailable`. |
| `mcp_source_url_runtime_enforce` | `mcp.source_url_runtime_enforce` | `AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE` | `true` | yes | Enforces the DNS-free half of the url policy (scheme + literal-IP checks) every time Agnes dials an http/sse MCP source with a credential — passthrough tool calls over REST, SSE and Streamable HTTP, scheduled materialize, admin introspection and an analyst's own connection test — not only when a source is configured (#1216). On by default since AGN-008: a refused url (link-local, reserved or unspecified literal IP, cleartext http to a public literal IP, a non-http(s) scheme, a missing host) fails at call time before any credential is resolved. Private, loopback and hostname urls are not affected. Every refused row shows as `would_refuse` in the `url_policy_verdict` column of the admin MCP source list (`GET /api/admin/mcp-sources` / `agnes admin mcp source list`) and is logged as a WARNING at startup. Fix its url; turning this off restores the unenforced behaviour. |
| `agent_profiles` | `agent_profiles.enabled` | `AGNES_AGENT_PROFILES_ENABLED` | `true` | no — deliberately env-var-only kill switch (owner decision on #1186) | Grandfathered — shipped enabled before this flag existed. Gates the `/agents` builder and the `/api/v1/agents*` management + runtime API (and its CLI clients, `agnes agent`/`agnes chat`). Does not gate default-agent seeding, chat attribution, or the broker's agent policy — those are internal mechanisms, not HTTP surface. Set the env var, or hand-edit the static `instance.yaml`, and restart. |
| `agent_inbound_triggers` | `agents.inbound_triggers.enabled` | `AGNES_AGENT_INBOUND_TRIGGERS_ENABLED` | `false` | no — deliberate security lock: it opens an endpoint that starts agent runs without a session credential | Gates the public `POST /api/v1/triggers/{trigger_id}/fire` endpoint (signed webhooks with the `agnes`, `github` or `linear` verifier). While off every fire URL answers `404`; owners can still create and manage triggers. Needs the Postgres app-state backend. See [`agents.md`](agents.md) → *Inbound triggers*. |
| `access_policies` | `access_policies.enabled` | `AGNES_ACCESS_POLICIES_ENABLED` | `false` | yes | Table access policies (row filtering + column masking via one admin-authored SQL policy per non-distributed table). New feature — off by default. Gates *attaching* a policy at `PUT /api/admin/registry/{id}` only; a table that already carries one stays protected — and the distribution interlock (a policied table can't be made distributable, and no other row may point at its physical source while distributable) stays enforced — regardless of this flag's later state. |
| `access_policy_auto_snapshot_max_bytes` | `access_policies.max_bytes_per_auto_snapshot` | `AGNES_ACCESS_POLICY_AUTO_SNAPSHOT_MAX_BYTES` | `10737418240` (10 GiB) | yes | Cost guardrail (bytes) for `agnes pull`'s auto-snapshot of an access-policied `server_only` table (#2536, follow-up to #1979): the first time an analyst has no local copy, `pull` fetches their own filtered slice via the same `POST /api/v2/scan` mechanism `agnes snapshot create` uses, gated by this *estimated*-scan check (mirrors `data_source.bigquery.max_bytes_per_materialize`'s own pattern). Exceeding the cap — or the table's engine being unable to price the scan at all — is never a silent skip: `agnes pull` names the table on stderr and points at `agnes snapshot create <table> --select ... --where ...` for a narrower manual fetch instead. Set `0` to disable auto-snapshot entirely (falls back to the plain skip `server_only` tables without a policy already get). The resolved cap rides the sync manifest's `access_policy_auto_snapshot_max_bytes` field, since the CLI runs on the analyst's laptop with no direct access to `instance.yaml` or the server-config overlay. Refresh of an existing auto-snapshot is deliberately manual only (`agnes snapshot refresh <table>`) — this flag governs the first fetch, not a recurring one. |
| `graph` | `graph.enabled` | `AGNES_GRAPH_ENABLED` | `false` | yes | Node graph over Collections (design doc `2026-08-27-fact-graph-over-collections-design.md`) — typed nodes and edges extracted from Collections documents, each claim carrying its evidencing document, verbatim quote and date. Gates the whole `/api/graph*` router (`404` when off — see `app.auth.access.require_graph_enabled`). Postgres-only (A3 ratchet): a DuckDB-backed instance answers a typed `501` regardless of this flag. New feature — off by default. Read surface (`search`/`neighbors`/`claims`, any authenticated caller) and write surface (`ingest` + corrections CRUD/export, scheduler-token-or-admin) both live behind this one flag. The read surface is available across all three surfaces — REST, `agnes graph search\|neighbors\|claims`, and the `graph_search`/`graph_neighbors`/`graph_claims` MCP foundation tools; the write surface is REST-only by design (a producer/admin contract, not an analyst command). |
| `graph_visibility_mode` | `graph.visibility_mode` | `AGNES_GRAPH_VISIBILITY_MODE` | `any_evidence` | yes | Node-graph subject existence rule (design doc §4): `any_evidence` — a subject is visible if AT LEAST ONE of its claims is in a readable collection (default). `all_evidence` — visible only if ALL of its claims are readable; hides strictly more within one grant snapshot (not a general monotonic guarantee across grant changes). Facts and edges use the same rule. |
| `wallet` | `wallet.enabled` | none | `false` | yes | Agent Wallet (experimental): agents pay x402 services from the instance's operating wallet within a Spending Mandate a user gives them. Gates only NEW spending authority (`require_wallet_spending_enabled`, `404 wallet_disabled`); reconciliation, finance views, freezes and key provisioning keep working when it is off. The `/wallet` page and its rail item show to Agent Wallet grant holders while it is on, or once any wallet has ever been provisioned. Postgres-only (A3 ratchet). No environment override, by design: an admin changes it on the running instance. |
| `wallet_intent_check` | `wallet.intent_check_enabled` | none | `true` | yes | Before a Wallet Purchase is signed, a model compares it with the Spending Mandate's task and refuses a mismatch. Read per call; no environment override. |
| `voice_calls` | `voice.enabled` | none | `false` | yes | Voice calls to agents (experimental): users call an agent from its card on `/agents` or by dialling the agent's phone number, and a speech-to-speech model answers with the agent's instructions. Needs the Gemini API key (and the Twilio credentials for phone calls) in the vault, set through `/api/admin/voice-secrets` or `agnes admin voice-secret set`; without them calls answer `503 voice_not_configured`. Also gates instructions from an artifact: while off, `/api/v1/agents/{agent_id}/instruction-artifact` answers `404 {"kind": "voice_calls_disabled"}` and the `/agents` owner pane hides the section; an agent already bound keeps following its artifact. Postgres-only (A3 ratchet). Read per call; no environment override. |
| `push_notifications` | `push.apns.enabled` | none | `false` | yes | Push notifications to the Agnes iPhone app: a notification when an answer is ready or an approval or question is waiting, sent through Apple's push service from the worker. Needs the Apple team ID, the bundle ID and the key ID of each environment in the `push.apns` settings, and the signing keys in the vault, set through `/api/admin/push-secrets` or `agnes admin push-secret set`; without them nothing is queued or sent, and device registration answers `503 push_not_enabled`. Postgres-only (A3 ratchet). Read per call; no environment override. |
| `sharepoint` | `sharepoint.enabled` | `AGNES_SHAREPOINT_ENABLED` | `false` | yes | The WHOLE SharePoint connector, one flag (2026-09-01 flag consolidation — see the migration note below): the connect wizard and every `/api/admin/sharepoint/*` route (`409 feature_disabled` when off), document crawling/extraction (`corpus-extraction` job kind, the `extraction.schedule` sweep, the Microsoft Graph change-notification receiver at `POST /api/webhooks/sharepoint/{connection_id}`, `404` when off), and source-ACL mirroring (`sharepoint-acl-sync`/`sharepoint-subtree-sweep` jobs, permission zones, the fact/upload ingest gate). Per-scope choices (`access_mode='mirrored'`, `anonymize`) still live in the wizard — this flag only decides whether the connector exists at all. New feature — off by default. Turning extraction on is NOT enough by itself to run the worker: a process must actually poll the `extraction` lane (`AGNES_WORKER_LANES`, e.g. the `extraction-worker` Compose profile), which sets `AGNES_ROLE=worker`, a role split, so the deployment also needs the multi-process prerequisites (Postgres app-state, explicit `JWT_SECRET_KEY`/`SESSION_SECRET`, `coordination.backend: redis`) — see [`DEPLOYMENT.md#multi-process`](DEPLOYMENT.md#multi-process). `extraction.schedule` and `extraction.timeout_s` are editable from `/admin/server-config` in the separate (switch-less) `extraction` section; neither carries a deploy-time env override — the `AGNES_EXTRACTION_PRODUCER_*` locks were removed together with the external producer mode (the built-in in-process pipeline is the only pipeline). |
| `image_transcription` | `extraction.image_transcription.enabled` | — | `true` | yes (live) | Sends collection image uploads to the same model provider selected for scan OCR. Default on preserves existing image search. Off leaves images pending with an explicit disabled reason, without sending their bytes to the provider. Reprocess them after enabling to index their text. |
| `extraction_facts` | `extraction.facts.enabled` | `AGNES_EXTRACTION_FACTS_ENABLED` | `false` | yes | The LLM stage of the built-in extraction pipeline (`connectors/sharepoint/facts_extraction.py`) — after a successful crawl, read each newly ingested prose document and turn it into evidence-carrying graph facts, shipped through the same `POST /api/graph/ingest` contract an external producer would use. A **cost** switch, which is why it is off by default and separate from `sharepoint.enabled`: this is the only stage that spends model tokens per document — a live 187-document pass measured $0.0542/document on the default Haiku-class model (`config/instance.yaml.example`'s `facts` block, `docs/superpowers/specs/2026-09-02-fact-extraction-cost-levers.md`), roughly 3× on Sonnet; re-measure rather than trust either figure blindly. Needs `graph.enabled` too — with the fact-graph surface off the pass is skipped rather than writing claims no endpoint would serve. Spreadsheets and CSVs are sent like any other document (their converted markdown tables carry facts too) — dense/tabular text is charged a tighter token ratio and, if too large even at the token budget, skipped rather than truncated to a meaningless head (`docs_skipped_too_large_tabular`); a binary/decode-garbage document (a failed conversion) is skipped outright (`docs_skipped_garbled_text`). A re-run re-extracts only documents whose content, model, or effective prompt changed. Companion keys in the same section: `extraction.facts.concurrency` (documents extracted in parallel, default 3, clamped to [1, 16]; 1 is exactly sequential) and `extraction.facts.model` (optional per-stage model override). The prompt itself is editable at `/api/admin/prompts/facts-extraction`; the ontology comes from the semantic-model store. |
| `acl_guarantee_mode` | `acl_sync.guarantee_mode` | `AGNES_ACL_GUARANTEE_MODE` | `must_not` | yes | Cross-audience-leak posture (design Q7). `must_not` (default) = fail closed: broken-inheritance subtrees are always excluded, mirrored grants are suspended past `acl_sync.max_stale_hours`, and untagged claims in an audience-tiered scope are admin-only. `should_not` = best effort: advisory overrides allowed, stale grants persist with warnings, untagged claims stay unrestricted within their collection. |
| `sharepoint_read_model` | `sharepoint.read_model` | — (no environment override) | `collection` | yes | Which access model decides who sees SharePoint content: `collection` (default, the existing model) or `document` (each document by its own SharePoint permissions). A change from `collection` to `document` is refused with `422 sharepoint_origin_classification_pending` while ingested items still lack an origin classification, and with `422 requires_postgres_backend` on a DuckDB app-state backend; a save that keeps `document` is never refused. |
| `acl_max_stale_hours` | `acl_sync.max_stale_hours` | `AGNES_ACL_MAX_STALE_HOURS` | `72` | yes | `must_not` mode only: hours a failed ACL sync may leave mirrored grants standing before they are suspended (deleted until the next successful sync rewrites them). |
| `acl_sync_interval_hours` | `acl_sync.interval_hours` | `AGNES_ACL_SYNC_INTERVAL_HOURS` | `4` | yes (live — the scheduler re-reads it every minute) | Hours between SharePoint ACL sync runs (scope + zone root permission re-reads). The source-side revocation window is at most this long. |
| `acl_sweep_interval_days` | `acl_sync.sweep_interval_days` | `AGNES_ACL_SWEEP_INTERVAL_DAYS` | `1` | yes | Days between full `sharepoint-subtree-sweep` passes (broken-inheritance folder detection, spec §3(b)) for one connection's mirrored scopes. The scheduler row itself already fires daily (native cron); this is a per-connection self-guard against a restart-refire, not the primary cadence. Daily by default so a newly broken-inheritance subtree is detected within ~a day (MUST NOT posture); raise it if the Graph probe budget on a very large tenant becomes a problem. |
| `product_events` | `product_events.enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Product events: Agnes records what people and agents do (which action, when, from which client, how long it took, whether it worked; never a prompt, message, title, comment, query or file name) in a table on the instance and sends it in JSON batches to the receiver set under `product_events.endpoint`. People appear only as hashed ids, and `product_events.include_person` removes even those from what is sent. Off: nothing is recorded, no queued event is sent and nothing else leaves the instance except an admin's *Send test*; events already queued stay until the retention window ends. Postgres only: on the DuckDB app-state backend the switch has no effect and the admin routes answer a typed `501`. Live: the worker re-reads the switch on every flush. The other settings (`endpoint`, `instance_slug`, `crm_account_id`, `domain_accounts`, `include_person`, `batch_size`, `flush_interval_s`, `retention_days`) are the `product_events` section of `/admin/server-config`; the receiver's header and path secret are vault rows set with `agnes admin product-events auth-header|endpoint-secret`. See [`superpowers/specs/2026-10-16-agnes-usage-events-design.md`](superpowers/specs/2026-10-16-agnes-usage-events-design.md). |
| `knowledge_repository` | `knowledge_repository.enabled` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Personal Knowledge Repositories: Agnes hosts a private git copy of a person's Scout vault at `/knowledge-repository.git`, which only that person fetches and pushes with their own token; admins see counts and sizes (`GET /api/admin/knowledge-repositories`) and can erase one, never read it. Members of `knowledge_repository.include_groups` may create one (empty, so nobody, until set). Off: the git route and `/api/me/knowledge-repository` answer `404`; repositories already created stay on disk, and the admin count and erase keep working. Postgres only: on the DuckDB app-state backend the routes answer a typed `501`. Live: read on every request. The switch also gates the Repository Writer Lease (`/api/me/knowledge-repository/lease`, `agnes knowledge-repo lease`, the `knowledge_repository_lease` MCP tool); from a repository's first lease on, a push without the current lease is refused. The other settings (`max_repository_mb`, `max_blob_mb`, `default_local_only_paths`, `lease_ttl_minutes`) are the `knowledge_repository` section of `/admin/server-config`. See [`superpowers/specs/2026-10-20-scout-in-agnes-design.md`](superpowers/specs/2026-10-20-scout-in-agnes-design.md). |

> **Migration note (2026-09-01):** four separate SharePoint flags —
> `extraction.enabled` (`AGNES_EXTRACTION_ENABLED`),
> `extraction_webhook.enabled` (`AGNES_EXTRACTION_WEBHOOK_ENABLED`),
> `acl_mirroring.enabled` (`AGNES_ACL_MIRRORING_ENABLED`), and
> `acl_sync.zones_enabled` (`AGNES_ACL_ZONES_ENABLED`) — collapsed into the
> single `sharepoint.enabled` (`AGNES_SHAREPOINT_ENABLED`) switch above.
> None of the four old config keys or env vars are read anymore. An
> instance that had `extraction.enabled: true` (or any of the other three)
> must set `sharepoint.enabled: true` (or `AGNES_SHAREPOINT_ENABLED=1`) on
> upgrade, or the whole connector — including extraction — goes dark.
> Permission zones (previously the opt-in `acl_zones` switch) are no longer
> a separate choice: whenever the connector is on, a broken-inheritance
> folder is always promoted to its own permission zone rather than merely
> excluded.

### `maintainer_ops`

A permanent configuration switch (`purpose="config"`), not a rollout switch: it
gates the maintainer ops tables, which the organization that owns the instance
turns on only when it has agreed, as with `product_events`, so its default must
never be flipped to on and the "Done" step of the lifecycle above does not
apply to it. Its row is in the table above. What the tables hold and how they
differ from the other exports:
[`observability.md`](observability.md#maintainer-ops-tables--operating-numbers-pulled-by-the-operator).
Who may read them: [`RBAC.md`](RBAC.md#maintainer-ops-tables-the-agnes-ops-package).
The operator's one-time setup:
[`runbooks/maintainer-ops-service-account.md`](runbooks/maintainer-ops-service-account.md).

### `artifacts.summaries.llm_enabled` (Artifacts)

Not a separate switch row — a sub-key of the locked `artifacts` section, set
in `instance.yaml` (`artifacts.summaries.llm_enabled`) or with
`AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED`. Default `false`. When on, a version
published without an author summary gets one from the server-side LLM
through the `artifacts-summarize` worker job; the job re-reads the switch, so
turning it off stops pending jobs too. Full context:
[`docs/artifacts.md`](artifacts.md) → *Summaries and keywords*.

### `artifacts.chat.enabled` (Artifacts)

Not a separate switch row — a sub-key of the locked `artifacts` section, like
`artifacts.usage_telemetry.enabled`: set in `instance.yaml`
(`artifacts.chat.enabled`) or in `/admin/server-config`, no environment
variable, read on every call (`app.instance_config.artifact_chat_enabled`), so
a save applies without a restart. Default `false`. The instance switch for
"Ask Agnes" in artifacts — a companion chat a reader opens from the reader
menu, grounded in the artifact. It gates the per-artifact opt-in
(`chat_enabled`) and pinned agent (`chat_agent_id`) on every surface (`409
artifact_chat_disabled` while off), the detail page's Ask Agnes panel (not
rendered while off), the reader menu's "Ask Agnes" item and the detail page's
Ask button (both offered only while on and the artifact opted in), ask-mode
embed codes, and the `artifact-companion` chat profile itself (a companion session
cannot be created, spawned, resumed or continued while it is off — every turn
re-reads it). Full context: [`docs/artifacts.md`](artifacts.md) → *Companion
chat ("Ask Agnes")*.

### `artifacts.limits.*` (Artifacts)

Not switches — numeric caps under the `artifacts` feature, every key
editable live in `/admin/server-config` (`app.instance_config.
artifacts_limits`). Listed here rather than in the flags table above
because they tune an already-on feature rather than turn one on. Full
context: [`docs/artifacts.md`](artifacts.md) → *Limits and usage*, *Live
data*.

| Key | Default |
|---|---|
| `max_html_bytes` | 30 MiB (`31457280`) |
| `max_versions_per_day` | 200 |
| `max_comments_per_hour` | 100 |
| `max_live_versions` | 50 |
| `max_concurrent_streams` | 32 |
| `max_exports_per_hour` | 20 |
| `diff_max_bytes` | 2 MiB (`2097152`) |
| `max_webhooks_per_artifact` | 5 |
| `max_watch_channels_per_user` | 20 |
| `max_webhook_tests_per_hour` | 20 |
| `max_reads_listed` | 200 |
| `max_rows_per_query` (live data) | 5000 |
| `query_timeout_s` (live data) | 60 |
| `max_result_bytes` (live data) | 5 MiB (`5242880`) |
| `max_refreshes_per_day` (live data) | 500 |
| `max_filtered_runs_per_hour` (live data) | 60 |
| `max_filtered_runs_per_identity_per_hour` (live data) | 300 |
| `max_filtered_cache_bytes_per_artifact` (live data) | 32 MiB (`33554432`) |
| `min_refresh_interval_s` (live data) | 60 |
| `default_refresh_interval_s` (live data) | 3600 |

## The `instance.experience` preset

Originally a one-line switch that flipped the DEFAULTS of every
experience-coupled knob between a `classic` and a `redesign` world (spec
`docs/superpowers/specs/2026-08-07-default-chrome-ux-parity.md`). Wave 0
(2026-08, `docs/superpowers/specs/2026-08-13-grounded-analyst-workspace-design.md`)
retired the `classic` side of that choice — the classic experience (topnav
chrome, pre-redesign pages, legacy chat) no longer exists, so there is
nothing left for the preset to switch between.

It is therefore no longer a switch: the registry entry, the
`/admin/server-config` field, the flag-inventory row and the customer-instance
module's per-VM `experience` field were all removed, and
`get_experience()` returns `redesign` unconditionally. A leftover
`instance.experience` key or `AGNES_INSTANCE_EXPERIENCE` env var is ignored —
with a one-time startup warning when its value is anything but `redesign` —
so an older `instance.yaml` still boots.

The preset survives only as the source of two DEFAULTS: it defaults
`instance.theme` to `paper` and `features.stack_auto_membership` to `true` —
any per-knob env/yaml setting still wins, and per-knob precedence is
unchanged
(`env(knob) > yaml(knob) > preset-implied default > built-in default`).
`instance.ui_layout` is no longer part of the coupling: the rail chrome is
now the only chrome, hard-wired independently of this preset (a configured
`ui_layout`/`AGNES_UI_LAYOUT` is tolerated but inert — ignored, with its own
startup warning when the value is anything but `rail`,
startup warning; see `docs/CONFIGURATION.md`). Deliberately NOT coupled:
`store.verification_enabled` (a governance opt-in — it needs a reviewer, not
a theme) and `library.show_unverified_trust` (the trust vocabulary is
already gated to the paper theme itself). The `/admin/server-config` flag
inventory labels preset-sourced flag defaults with a `preset` badge.
