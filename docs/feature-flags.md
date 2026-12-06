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
def feature_enabled(*keys: str, env_var: str | None = None, default: bool = False) -> bool: ...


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
  switches are editable; the locked ones (`data_apps`,
  `data_apps_allow_same_origin`, `artifacts`,
  `agent_profiles`, `agent_inbound_triggers`, `super_admin`) each state their reason in `lock_reason` — e.g. `data_apps` is read per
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
  attribute name holding the resolved flag (`chat`, `chat_approvals` and
  `chat_provider` are the current three). `switch_value()` raises `ValueError` for any switch that
  sets this rather than risk returning a value the runtime does not
  actually use — see "How to add a switch" below.
- `purpose`, `issue`, `introduced`, `default_on_since` — the lifecycle fields,
  see "Lifecycle of a feature switch" below. `purpose` is required on every
  entry; the other three are required or forbidden depending on it.
- `description` — the operator-facing summary shown in the panel.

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
that once shipped an MCP switch without a write path.

## Lifecycle of a feature switch

A verified feature ships enabled unless it needs a switch. Staged enablement
uses a rollout switch, which starts with `purpose="rollout"` and
`default=False` and gates every entry point while off. A capability that needs
an emergency off control gets a default-on kill switch. Reuse the capability's
switch across its surfaces. See [When a feature needs a rollout switch](../CONTRIBUTING.md#when-a-feature-needs-a-rollout-switch).

**The three purposes** (the `purpose` field):

- `rollout` — gates a new feature through the lifecycle below. Temporary by
  design.
- `kill` — a permanent emergency off switch, default on. Added together with
  a capability that needs a shutdown independent of a deployment, or kept from
  a rollout switch when that is removed.
- `config` — a permanent setting (mode, limit, integration toggle, security
  posture) that admins choose per instance. Not part of a feature rollout.

**The lifecycle of a rollout switch:**

1. **New.** The switch exists with `default=False`. The feature is off on every
   instance until that instance's admin turns it on in `/admin/server-config`.
2. **Done (shipped).** The feature's owner judges it finished and ready for
   every instance. A PR then flips the switch to `default=True` and records the
   date in `default_on_since`.
3. **Removed.** Within 30 days after `default_on_since`, a PR deletes the
   switch and the switch-off code path. Alternatively that PR deliberately
   reclassifies the switch as `purpose="kill"` with a one-line reason in its
   `description`.

A rollout switch with `default=True` whose `default_on_since` is more than 30
days old is **overdue**. A rollout switch still `default=False` more than 60
days after `introduced` is **stale**: its owner flips the default, removes the
feature, or reclassifies the switch as `purpose="config"` with a one-line
reason.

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
`default_on_since="<today, ISO>"`. Say in the PR description why the feature
is ready.

**Removing a switch.** Delete the `Switch` entry and
the switch-off code path, keeping the on path at each read site, and drop any
documentation text that names the switch. A `features.<key>` left in an instance's `instance.yaml` or overlay
after the switch is gone is read by nothing: it is ignored, and the panel no
longer lists it, so it needs no migration and an admin may delete it. To keep it as a permanent kill switch
instead, set `purpose="kill"`, drop `default_on_since` and say why in
`description`.

**The weekly check.** `.github/workflows/switch-lifecycle.yml` runs every
Monday and on demand. It runs
`python3 scripts/dev/switch_lifecycle.py --overdue-days 30 --stale-days 60`,
which lists every rollout switch with its age and state (new, stale,
default-on, overdue), writes the report to the job summary and fails when a
switch is stale or overdue. It never runs on
a pull request.

## How to add a switch

1. Choose the purpose. A temporary rollout switch uses `purpose="rollout"` with `default=False`,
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
5. An editable, live, off-by-default `bool` switch gets an entry in the RC
   flag sweep, `SWEEP` in `tests/remote/test_admin_config.py`: at least a
   `SweptFlag(<config_keys>)`, plus a probe when the description states an
   off-state contract (a status and error code, or a field that is null while
   off). A switch that must not be toggled on a shared instance goes into
   `EXCLUDED_FROM_SWEEP` with its reason instead. `tests/test_switches.py`
   fails the PR that adds a switch without either. A `StatusProbe` states
   each persona's status in both states, and a persona the switch leaves
   refused while on gets that refusal's code too (`on_code`); a switch that
   another switch overrides names it (`surface_needs_off`). For a `SWEEP`
   entry, before the PR is ready, run the sweep once against a local instance
   with its prerequisite switches set and the switch itself off in a state the
   sweep can restore: its key absent from both the admin overlay and
   `instance.yaml` (when it defaults to off), or set to `false` in the admin
   overlay; not `false` only in `instance.yaml`:
   the sweep turns it on, checks both states and restores it, and skips when
   the switch is already on. The PR shows that switch's sweep case passing, not
   skipped; the RC sweep is not where its expectations are first checked. An
   `EXCLUDED_FROM_SWEEP` entry has no case to run.
6. See `CONTRIBUTING.md`'s sync-map — a new user-visible switch is a
   tracked row there too.

## Where the switches are listed

The registry, `app/switches.py::SWITCHES`, is the list of switches: one entry
per switch with its name, config keys, environment variable, default,
whether an admin can change it and why not, its purpose, issue and
introduction date, and the operator-facing `description`. This doc keeps no
copy of it. On a running instance the **Feature flags** panel on
`/admin/server-config` and the `feature_flags` block of
`GET /api/admin/server-config` show each switch with its effective value and
where that value came from; `python3 scripts/dev/switch_lifecycle.py` lists
every rollout switch with its age and state. What a feature does while on
and off belongs in the feature's own documentation.

Not a switch: BigQuery's enforcement mode
(`service` or `passthrough`). It is a property of each BigQuery source
connection and, as an override, of a single table, so it lives on those rows
rather than in `instance.yaml`; the earlier `data_source.bigquery.enforcement_mode`
key is retired. See [`source-permissions.md`](source-permissions.md#where-the-mode-is-set).


> **Migration note (2026-09-01):** four separate SharePoint flags —
> `extraction.enabled` (`AGNES_EXTRACTION_ENABLED`),
> `extraction_webhook.enabled` (`AGNES_EXTRACTION_WEBHOOK_ENABLED`),
> `acl_mirroring.enabled` (`AGNES_ACL_MIRRORING_ENABLED`), and
> `acl_sync.zones_enabled` (`AGNES_ACL_ZONES_ENABLED`) — collapsed into the
> single `sharepoint.enabled` (`AGNES_SHAREPOINT_ENABLED`) switch.
> None of the four old config keys or env vars are read anymore. An
> instance that had `extraction.enabled: true` (or any of the other three)
> must set `sharepoint.enabled: true` (or `AGNES_SHAREPOINT_ENABLED=1`) on
> upgrade, or the whole connector — including extraction — goes dark.
> Permission zones (previously the opt-in `acl_zones` switch) are no longer
> a separate choice: whenever the connector is on, a broken-inheritance
> folder is always promoted to its own permission zone rather than merely
> excluded.

### Copilot selection

Copilot is the default chat engine on Postgres app-state: an unset
`chat.harness` resolves to `copilot` there and to `claude-code` on DuckDB
app-state, and the `copilot_conversations` rollout and its
`chat_durable_turns`, `agent_job_durable_runs` and `agent_run_cancel`
prerequisites are on by default (since 2026-12-03). An explicit
`chat.harness: claude-code` keeps the Claude engine. Each remains an
independent switch: selecting Copilot or enabling its rollout never overrides
an explicit off value. An administrator saves the complete selection in
[one validated configuration update](CONFIGURATION.md#copilot-model-routing);
startup also refuses an incomplete selection. People using chat do not configure
model routing, preparation or background execution. No separate early-admission,
gateway executor or scheduled-result posting rollout is required.

Provider and harness changes require a coordinated gateway and worker restart.
The rollout and prerequisite switches remain live. Off settles pending questions
without dispatch, retains their receipts and defers valid background result
delivery until re-enabled. It does not reverse schema migrations or prove that
an already dispatched request stopped. Current access, model pins, budgets and
runtime capability checks still apply; foundation tool delivery retains its
independent setting.

The former `copilot_harness`, `copilot_model_routing`,
`copilot_fast_conversation`, `copilot_conversation_prewarm` and
`copilot_conversation_background_runs` switches remain retired. Persisted
values are ignored and hidden; send `null` through server configuration to
remove them. They do not enable the new rollout.

### `ops_export`

A permanent configuration switch (`purpose="config"`), not a rollout switch, for
the same reason as `product_events`: it decides whether
operating numbers leave the instance, which the organization that owns the
instance turns on only when it has agreed, so its default must never be
flipped to on and the "Done" step of the lifecycle above does not apply to it.
The scheduler's hourly `ops-export` row exists only while the instance is
provisioned, which the operator's provisioning call does and so does `agnes
admin ops-export setup` for a customer-operated instance; a switch and a token
set by hand never start a run. The provisioning call may set the switch once,
only on an instance that never stated a value; an admin's `false`, or a cleared Storage token, is never
overwritten. What is sent and how it fails:
[`observability.md`](observability.md#ops-export).

### `artifacts.summaries.llm_enabled` (Artifacts)

Not a separate switch — a sub-key of the locked `artifacts` section, set
in `instance.yaml` (`artifacts.summaries.llm_enabled`) or with
`AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED`. Default `false`. When on, a version
published without an author summary gets one from the server-side LLM
through the `artifacts-summarize` worker job; the job re-reads the switch, so
turning it off stops pending jobs too. Full context:
[`docs/artifacts.md`](artifacts.md) → *Summaries and keywords*.

### `artifacts.chat.enabled` (Artifacts)

Not a separate switch — a sub-key of the locked `artifacts` section, like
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

Not switches — numeric caps under the `artifacts` feature. The keys
listed in `/admin/server-config` are editable live there and the rest are
set in `instance.yaml` (`app.instance_config.artifacts_limits`). Listed here
because they tune an already-on feature rather than turn one on. Full
context: [`docs/artifacts.md`](artifacts.md) → *Limits and usage*, *Live
data*.

| Key | Default |
|---|---|
| `max_html_bytes` | 30 MiB (`31457280`), editable in Server config (1 MiB to 100 MiB) |
| `max_versions_per_day` | 200 |
| `max_comments_per_hour` | 100 |
| `max_live_versions` | 9999 |
| `max_concurrent_streams` | 32 |
| `max_exports_per_hour` | 20 |
| `diff_max_bytes` | 2 MiB (`2097152`) |
| `max_working_copies_per_user` (web editor) | 100 |
| `max_working_copy_bytes` (web editor) | 30 MiB (`31457280`) |
| `max_transfer_bytes` (ZIP export) | 512 MiB (`536870912`) |
| `max_transfer_manifest_bytes` (ZIP export) | 128 MiB (`134217728`) |
| `max_concurrent_imports` (ZIP import) | 4 |
| `max_pages_per_new_document` (web editor) | 30 |
| `max_links_per_revision` (page backlinks) | 500 |
| `max_asset_bytes` (artifact assets) | 200 MiB (`209715200`) |
| `max_asset_bytes_per_artifact` | 5 GiB (`5368709120`) |
| `max_assets_per_artifact` | 5000 |
| `max_comment_image_bytes` (comment images) | 10 MiB (`10485760`) |
| `max_concurrent_asset_uploads` | 8 |
| `asset_delete_grace_days` | 7 |
| `draft_retention_days` (unsent form answers) | 30 |
| `response_receipt_retention_days` (form answer receipts) | 90 |
| `max_sections_per_revision` (section editing) | 2000 |
| `max_media_conversions_per_call` (inline media conversion) | 200 |
| `max_concurrent_media_conversions` | 2 |
| `max_webhooks_per_artifact` | 5 |
| `max_watch_channels_per_user` | 20 |
| `max_webhook_tests_per_hour` | 20 |
| `max_reads_listed` | 200 |
| `max_rows_per_query` (live data) | 5000 |
| `publish_row_check_s` (live data, row check at publish) | 20 |
| `max_parameters_per_query` (live data, 1 to 100) | 20 |
| `query_timeout_s` (live data) | 60 |
| `max_result_bytes` (live data) | 5 MiB (`5242880`) |
| `max_refreshes_per_day` (live data) | 500 |
| `max_filtered_runs_per_hour` (live data) | 60 |
| `max_filtered_runs_per_identity_per_hour` (live data) | 300 |
| `max_filtered_cache_bytes_per_artifact` (live data) | 32 MiB (`33554432`) |
| `max_viewer_cache_bytes_per_reader` (live data) | 32 MiB (`33554432`) |
| `viewer_result_retention_s` (live data) | 72 hours (`259200`) |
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
