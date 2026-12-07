# Configuration Reference

This is the single authoritative map of everything an operator can customize
per instance. Three independent tiers feed an instance's behavior; the knob
table below names every resolver, its env override, its `instance.yaml` path,
and its default.

> The per-instance knob table is guarded by
> `tests/test_config_reference_coverage.py`: every `get_*` resolver in
> `app/instance_config.py` must appear here, so this doc cannot silently drift
> behind the code.

## How configuration resolves

Most knobs resolve in this order — **first non-empty wins**:

1. **Environment variable** (e.g. `AGNES_HOME_ROUTE`, `DATA_SOURCE`,
   `SLACK_TRANSPORT`) — set in `.env` / by Terraform. **Overrides everything.**
2. **`instance.yaml`** — the static base at `config/instance.yaml` deep-merged
   with the admin overlay written to `${DATA_DIR}/state/instance.yaml` by
   `/admin/server-config`. The overlay wins per-leaf. The one exception is
   the `chat:` section: the chat runtime reads it from the overlay alone and
   never from the static base, so a `chat:` block in `config/instance.yaml`
   has no effect (see `docs/cloud-chat.md` → *Docker provider* →
   *Configuration*).
   A `${VAR}` reference resolves wherever it appears in the static base. In
   the overlay it resolves only in a credential field (`api_key`,
   `client_secret`, `password`, …) outside `connectors`, and only for an env
   var bound to that exact field. The default bindings are `ai.api_key` →
   `ANTHROPIC_API_KEY`, `LLM_API_KEY` or `OPENROUTER_API_KEY`;
   `ai.anthropic_api_key` → `ANTHROPIC_API_KEY`; and
   `auth.keboola.client_secret` → `KEBOOLA_OAUTH_CLIENT_SECRET`.
   `AGNES_CONFIG_OVERLAY_ENV_REFS` replaces (not extends) them with
   comma-separated `<dotted.key.path>=<ENV_VAR>` entries, for example
   `ai.api_key=MY_PROXY_KEY`. Any other overlay reference stays literal text,
   and `/admin/server-config` refuses to save it.
3. **Built-in default** — baked into the resolver in `app/instance_config.py`.

> **Footgun:** because the env var wins over `instance.yaml`, an instance that
> pins a knob via an env var **cannot** later change it through the
> `/admin/server-config` UI — the UI writes the YAML tier, which the env tier
> shadows. Pin via env **or** manage via YAML, not both. (This is exactly why
> the Terraform `home_route` knob below writes its env line *only* when set to a
> non-empty value — see [Infra patterns](#infra-patterns-and-knob-reachability).)
> The UI warns you only for the fields listed under
> [Locked fields](#locked-fields). For every other env-pinned knob — the
> feature switches included — the save succeeds and changes nothing; the
> *Feature flags* table then shows the switch's source as `env`. Saving
> `data_source.type` or `query.max_rows` takes effect even when the legacy
> environment variable is still set (see the ownership map below).

### Locked fields

A locked field is rendered read-only with the name of the variable that pins
it, and a save that touches it — even with the same value — is refused with
`409 field_locked_by_deployment`. Only these fields
are locked:

| Field | Locked by | Notes |
|---|---|---|
| `auth.keboola.stack_url`, `auth.keboola.oauth_host`, `data_source.keboola.stack_url`, `data_source.databricks.host`, `support.intake_url`, `observability.otlp.endpoint` | `AGNES_CONFIG_ENDPOINT_LOCKS` | credential endpoints; see below |
| `support.intake_url`, `support.cutover_at`, `support.retry_interval` | the matching `AGNES_SUPPORT_*` variable, when non-blank | |
| `extraction.facts.cache_user_turn` | `AGNES_EXTRACTION_FACTS_CACHE_USER_TURN`, when set (blank included) | also overrides a per-connection value |
| `artifacts.summaries.llm_enabled` (`PUT /api/admin/artifacts/summaries`) | `AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED`, when set (blank included) | |

A field marked `editable: false` in the *Feature flags* table (a lock icon
with a reason) is a different thing: the key is not offered by the UI at all,
whatever the environment holds.

**Credential-endpoint pins.** `AGNES_CONFIG_ENDPOINT_LOCKS` pins the host a
server-held credential (Keboola Storage token, OAuth client secret, Databricks
token, support intake secret, OTLP collector headers) is sent to, so an admin cannot redirect a
credential they never see in clear. It is off by default. Format: a
comma-separated list of `<dotted.key.path>=<value>`, for example
`data_source.keboola.stack_url=https://connection.example.com`. A pinned value:

- replaces whatever `instance.yaml` holds for that field, for every reader —
  a stale overlay value is ignored with a one-time warning;
- is enforced where the credential is used: the Keboola and Databricks
  clients refuse any other host, including one stored in a
  `source_connections` row written before the pin, and the connection
  registry refuses to store an off-pin row;
- is refused as a change by `/admin/server-config` and by the `/configure`
  wizard;
- for `observability.otlp.endpoint` only, may be a private network address
  (RFC 1918 or IPv6 unique-local), and plain `http` to one — the trace
  collector inside the VPC (`docs/observability.md` → "OpenTelemetry
  export").

Only the six paths above can be pinned; any other entry is dropped with a
warning naming it. An entry given twice with **different** values is
withdrawn, and the field becomes editable again with a warning — the values
are compared as written, so `https://connection.example.com` and
`https://connection.example.com/` count as different. On a
Terraform-provisioned VM the variable is assembled from two module inputs:
`pin_keboola_endpoints = true` pins the three Keboola paths to
`keboola_stack_url`, and `config_endpoint_locks` appends free-form entries.
Do not name a Keboola path in `config_endpoint_locks` while
`pin_keboola_endpoints` is on.

A few structural knobs (lists/objects that don't round-trip through env vars —
`theme`, `custom_scripts`, …) are **YAML-only**; their rows show
`—` in the env column.

### A separate tier: the Initial Workspace Template

The **analyst workspace payload** and the **init prompt** rendered on `/home`
are NOT in this file's tier system — they come from a registered *Initial
Workspace Template* (IWT) seed repo, resolved as **operator IWT clone > bundled
snapshot in the wheel**. See
[`initial-workspace-override.md`](initial-workspace-override.md) and
[`seed-repo-contract.md`](seed-repo-contract.md). Configure it at
`/admin/server-config` → *Initial Workspace Template*.

### Infra patterns and knob reachability

Whether the **env-var tier** is reachable at deploy time depends on the infra
pattern serving the instance:

- **Self-contained infra** (the deployment writes its own `/opt/agnes/.env`):
  can set any `AGNES_*` env knob directly.
- **Upstream `infra/modules/customer-instance` module** (consumed via an
  `infra-vX.Y.Z` tag): can only set the env knobs the module exposes as
  Terraform variables. If the module doesn't expose a knob, that instance falls
  through to the `instance.yaml` tier (admin UI) for it.

The module's `dispatcher_image` / `runtime_secret_env` family are the
canonical always-wins-env example — those write real `.env` lines every boot,
by design (they're bootstrap secrets, not admin-owned presentation choices).

A separate, THIRD path exists for knobs that are UI-owned but still need a
day-1 value from Terraform: the **first-boot instance.yaml seed** (see
[Config ownership map](#config-ownership-map) below). `home_route`, `theme`,
`studio_enabled` and (D1 residual, 2026-08) `data_source.type`
are the canonical examples, and `instance_slug` and `llm_vertex` (the
instance's slug and where its LLM calls go) follow them — the module writes them into
`/data/state/instance.yaml` the very first time a VM boots and never again,
so `/admin/server-config` is the sole owner from day 2 onward. This is
deliberately NOT the env-var tier: it never touches `.env` and a later
Terraform apply/recreate cannot silently re-assert a value an admin already
changed. `data_source.type` additionally flips its own app-side precedence
(overlay wins over the `DATA_SOURCE` env var, not the reverse) — belt and
braces so a stale `.env` left over from before this change, or an
already-running container's baked-in environment, can't shadow a UI edit
either. Because a VM provisioned *before* this seed existed already has an
`instance.yaml` (so the "only when absent" seed above never fires on it),
`data_source.type` also carries a one-time, idempotent boot-time **backfill**:
on the first boot with the new startup script, it writes `data_source.type`
into the existing overlay from the still-available `$DATA_SOURCE` Terraform
variable — but only if the key is not already present, so it can never
overwrite a later admin edit. This is what actually migrates an
already-deployed VM; the precedence flip above only decides which value wins
once one exists.

Table definitions are not configuration in this sense: registered tables live
in the `table_registry` table of the app-state database, managed through
`/admin/tables` or `POST /api/admin/register-table`, not in `instance.yaml`.

---

## Adding a configuration value or secret

Configuration is spread over several layers with different precedence rules;
[`planning/configuration-surface-map.md`](planning/configuration-surface-map.md)
maps them and their disagreements. The target is one registry-driven store
([proposal](superpowers/specs/2026-09-21-single-source-config-design.md)),
which is not built yet. Until it is, every new configuration value or secret
follows the rule below, so nothing added now widens the sprawl or has to be
migrated twice.

**The rule: an admin can change a new value on a running instance, and the
change takes effect without restarting the container, pod or VM.**

`POST /api/admin/server-config` refuses undeclared keys in editable sections
and declared objects. Declare a new setting in `_KNOWN_FIELDS` or as a
`Switch` before adding its writer. Dynamic maps such as connector parameters
keep their existing keys, and settings with a dedicated edit policy still
follow that policy.

| What you are adding | Where it lives | How code reads it | How it is set |
|---|---|---|---|
| Non-secret setting (URL, timestamp, limit, mode, list) | a key in `instance.yaml`, with its default in the resolver code | `get_value("section", "key", default=...)` from `app/instance_config.py`, inside the function that uses it, on every call | `/admin/server-config`, wired in `app/api/admin.py`. Declare the key in `_KNOWN_FIELDS`: the panel renders only declared keys and keys the overlay already holds, and the declared kind stops a numeric or boolean key whose name contains `token`, `secret` or `key` from being masked as a credential. A new section also goes into `_STATIC_EDITABLE_SECTIONS` and gets a classification in `_SECTION_BASELINE_EFFECT`; an editable section without one fails the module import. An on/off/mode knob is a `Switch` in `app/switches.py` instead (see [`feature-flags.md`](feature-flags.md)). |
| Secret (password, token, shared signing secret, API key) | a `system_secrets` vault row, Fernet-encrypted, named `<feature>/<name>` | `system_secrets_repo().get("<feature>/<name>")` on every call; `None` means the feature is off and fails clean | a write-only admin endpoint: `PUT` and `DELETE` plus a presence-only `GET`, gated by `require_admin`. The value is never returned and never written to the audit record. Take the route shape from `app/api/admin_slack_secrets.py`, but audit through `log_safe` (its `_audit` helper predates that rule). The endpoint also meets every new-endpoint row of the sync-map in [`CONTRIBUTING.md`](../CONTRIBUTING.md#sync-map): audit posture and catalog entry, a CLI command, an `_EXEMPT` classification with no MCP tool (vault writes are never MCP-exposed, see *API coverage* there), and the API reference. |

Both paths already work at runtime. An overlay save is picked up within
seconds by every process that shares the state disk, because
`app/instance_config.py` re-reads the overlay when its `_overlay_fingerprint`
(mtime and size) changes. A vault row is read from the database, so every
replica sees a rotation on its next call.

A secret Agnes generates itself, with no value an operator supplies, is still a
vault row read on every call, created on first use, and gets a write-only admin
action that replaces it with a new server-generated value instead of a `PUT`.
Example: `artifact_guests/challenge_key`, the key artifact guest sign-in codes
are checked with, rotated by `POST /api/admin/artifact-guests/challenge-key/rotate`
or `agnes admin artifact-guests rotate-key` (it then ends every guest session
and unused code and link; the value is never shown).

A new value does not use any of these, whatever an existing neighbour does:

- a new environment variable, whether read as `os.environ.get(...)` or as an
  `os.environ.get(X) or get_value(...)` override pair;
- a Terraform variable, `runtime_secret_env`, a GCP Secret Manager entry, or a
  fleet `tfvars` field — anything that needs an apply, a `vm_revision` bump or
  a reboot to reach the app;
- a hand edit of `/opt/agnes/.env`, which the startup script rewrites on every
  boot;
- a secret in `instance.yaml`, a `${VAR}` reference, or a `*_env` field that
  holds the name of an environment variable;
- reading the value once — at import, into a module-level constant, in
  `create_app()`, or behind an `lru_cache` — which turns a live setting into a
  restart-bound one. An object that is expensive to build keeps the value it
  was built from and rebuilds when the current value differs;
- `app.secrets.persist_overlay_token`, a legacy bridge that projects a vault
  secret into `os.environ` for readers that still call `os.environ.get`
  (marketplace PATs, the initial-workspace PAT, the Anthropic key). It stays
  for those readers until they migrate; a new secret is read from the vault
  directly.

The same holds for an existing value that a fix needs changed on an
instance. When the fix would otherwise ask an operator to set an environment
variable or change infrastructure (Terraform, the startup script, `.env`),
make the value an admin setting instead: declare it in `_KNOWN_FIELDS` and
read it on every call. The old variable stays as a legacy source merged with
the setting, so instances that set it keep working. Example:
`security.ssrf_allowed_hosts`, which `AGNES_SSRF_ALLOWED_HOSTS` adds to.

**Tier 0 is the one exception**: values needed before the store can be opened
or its encrypted rows read. They are `DATA_DIR`, `STATE_DIR`, `CONFIG_DIR`,
`DATABASE_URL`, `AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`, `AGNES_ROLE`,
`AGNES_WORKER_LANES`, `AGNES_COORDINATION_BACKEND`, `AGNES_REDIS_URL`,
`JWT_SECRET_KEY`, `SESSION_SECRET` and `AGNES_BOOTSTRAP_TOKEN`. A new tier-0
value is rare, and its PR description says why it cannot live in the store.

**Worked example: mirroring issue reports to an external tracker.** The
settings (`intake_url`, `cutover_at`, `retry_interval`, and `inbound` and
`pull_interval` for an instance that fetches its changes) are keys of the
`support:` section, editable in `/admin/server-config`. The last two have no
environment source. The two shared secrets
are the vault rows `support/intake_secret` and `support/push_secret`, set
through the write-only `/api/admin/support-secrets` endpoint
(`agnes admin support-secret`). All of them are read on every call, so turning
the feature on for an instance is an admin action on that instance, with no
Terraform, Secret Manager, fleet change or restart. The one part of
`app/support_config.py` not to copy is its environment layer: each setting
resolves an `AGNES_SUPPORT_*` variable first and then `support.<key>` in
`instance.yaml`, and each secret resolves its variable first and then the
vault. That env-first precedence predates this rule (the module docstring
keeps the environment authoritative so a deployment that sets a variable keeps
control of it); a new value has no environment source at all.

Touching an existing value does not oblige you to migrate it, but do not add a
second source for it either: a value that already has an env override keeps
exactly the sources it has.

---

## Config ownership map

Every knob has exactly one process that writes it after an instance is up and
running — this table names it, so "why doesn't my `/admin/server-config`
change stick" has one place to check. Four owner shapes:

- **bootstrap-env** — a real `.env` line, rewritten on every boot by the
  provisioning script or set once by a self-contained deployment. Always
  wins over `instance.yaml` (see [How configuration resolves](#how-configuration-resolves));
  an admin cannot override it without hand-editing `.env` (or, on the
  upstream module, changing the Terraform variable and re-applying).
- **secret-manager** — fetched fresh from GCP Secret Manager at boot and
  written into `.env` as a bootstrap-env line; same reachability rule as
  bootstrap-env, plus rotation requires a new Secret Manager version (see
  `docs/RELEASING.md`'s Secret Manager gotcha).
- **first-boot-seed** — written into the writable `instance.yaml` overlay
  (`${DATA_DIR}/state/instance.yaml`) only when that file does not exist yet
  (a brand-new VM). Every later boot (recreate, apply, auto-upgrade) leaves
  the file alone. This is the D1 (2026-08) pattern: Terraform states the
  day-1 value, the admin UI owns everything after.
- **UI** — the admin overlay (`${DATA_DIR}/state/instance.yaml`), written
  exclusively through `/admin/server-config` (or `agnes admin config` /
  hand-editing the file). Agnes has no DB-native config store yet — "the UI"
  means this YAML overlay, not a database table.

| Knob | Owner | Change it via | What wins |
|------|-------|----------------|-----------|
| `instance.theme` (UI palette) | first-boot-seed (was bootstrap-env before D1) | `/admin/server-config` → Branding & UI (after day 1); `prod_instance.theme` / `dev_instances[].theme` (day-1 seed only) | `AGNES_INSTANCE_THEME` env (if hand-set) > `instance.yaml` > default |
| `instance.home_route` | first-boot-seed (was bootstrap-env before D1) | `/admin/server-config` (after day 1); `var.home_route` (day-1 seed only, module-wide) | `AGNES_HOME_ROUTE` env (if hand-set) > `instance.yaml` > default |
| `studio.enabled` | first-boot-seed (was bootstrap-env before D1) | `/admin/server-config` (after day 1); `var.studio_enabled` (day-1 seed only, module-wide — defaults to `false` now, and seeds only when explicitly `true`, since the app default flipped) | `AGNES_STUDIO_ENABLED` env (if hand-set) > `instance.yaml` > default |
| `instance.experience` | nobody — retired and inert | nothing to change: the value is fixed at `redesign`. A key or env var left over from before is ignored (a value other than `redesign` also logs a one-time startup warning); the Terraform module no longer accepts the field (a leftover `experience` in a caller's object is dropped by Terraform's type conversion) | n/a |
| `instance.{brand,brand_short,subtitle,copyright,logo_svg,favicon,custom_scripts}` | first-boot-seed (unchanged — the pattern D1 extends) | `/admin/server-config` (after day 1); the matching `prod_instance`/`dev_instances[]` fields (day-1 seed only) | env (per-field, if hand-set) > `instance.yaml` > default |
| `theme:` colour overrides (`theme.primary`, etc. — distinct from `instance.theme` above) | first-boot-seed (unchanged) | `/admin/server-config` (after day 1); `prod_instance.theme_colors` / `dev_instances[].theme_colors` (day-1 seed only) | `instance.yaml` > default (YAML-only, no env override) |
| `database.backend` | first-boot-seed (unchanged — the A1 pattern D1 follows) | the DB backend state machine / migration UI (after day 1); seeded `side_car` on a fresh VM | state-machine-managed; not a plain env/YAML precedence |
| `data_source.type` (the connector: `keboola`/`bigquery`/`local`) | first-boot-seed (was bootstrap-env before D1 residual) | `/admin/server-config` (after day 1); `var.data_source` (day-1 seed only, module-wide) | **`instance.yaml` > `DATA_SOURCE` env > default** — protects against stale environment values from before the migration (see `get_data_source_type()`) |
| `query.max_rows` (server query row ceiling) | UI | `/admin/server-config` or `instance.yaml` | `instance.yaml` > legacy `AGNES_MAX_QUERY_ROWS` > default |
| `instance.slug` | first-boot-seed (when the module is given `instance_slug`) | `/admin/server-config` (after day 1); `POST /auth/llm/provision` also sets it when sent; `prod_instance.instance_slug` or `dev_instances[].instance_slug` (day-1 seed only) | `instance.yaml` > default (unset) |
| `ai.provider`, `ai.vertex.project_id`, `ai.vertex.region`, `ai.model`; `chat.llm.provider`, `chat.llm.vertex.project_id`, `chat.llm.vertex.region`, `chat.llm.model`; `chat.vertex_background_model` | first-boot-seed (when the module is given `llm_vertex`) | `/admin/server-config` (after day 1), the only way to replace a model or leave Vertex; `POST /auth/llm/provision` re-points the Vertex project and region and fills a model only while it is unset; `prod_instance.llm_vertex` or `dev_instances[].llm_vertex` (day-1 seed only) | unchanged: the overlay over the static `instance.yaml`; the routing keys apply live |
| `features.{better_search,search_index_mirror,library_knowledge_map,graph_merge_tools,graph_write_time_resolution,graph_auto_reconcile,graph_word_order_key}`, `graph.{source_anchors,record_route,record_organisations,record_unknown_sources,typed_values,exact_answers,document_status}`, `extraction.facts.coverage_manifest_enabled` (the Terraform seed writes `true`; a Compose install never runs it and keeps the application defaults; `features.bge_m3_default` is not seeded, because bge-m3 needs about 2.3 GB in the API process and the module's default VM has 2 GiB) | first-boot-seed | `/admin/server-config` (after day 1); module-wide, no variable (day-1 seed only, so an instance whose `instance.yaml` exists keeps its own values) | `instance.yaml` > application default |
| `search.embeddings.{url,model,dimensions,timeout_ms}`, `search.reranker.{url,model,prompt_template,timeout_ms}` (the API key is not seeded: it is the vault row `search/api_key`) | first-boot-seed (when the module is given `search_models`) | `/admin/server-config` or `agnes admin config apply` (after day 1); `prod_instance.search_models` or `dev_instances[].search_models` (day-1 seed only) | `instance.yaml` > default (the built-in model, no re-ranker) |
| `chat.enabled` (the seed writes only `true`, for `llm_vertex.chat_enabled = true`) | first-boot-seed | `/admin/server-config` (after day 1; a change needs a restart); `POST /auth/llm/provision` turns it on but never overrides an explicit `false` | `AGNES_CHAT_ENABLED` env > the writable overlay > `false` (the static `instance.yaml` is not read for it) |
| Per-connection `data_source.{keboola,bigquery,snowflake,databricks}.*` settings (credentials, stack URL, etc.) | bootstrap-env / `instance.yaml` (mixed) | `.env` (self-contained infra) or the relevant Terraform variable + re-apply; `/admin/server-config` also writes `instance.yaml` | env > `instance.yaml` > default — **unchanged, see D2** (a connection model for derived sources) |
| `SERVER_URL` / `AGNES_BASE_URL` / `DOMAIN` | bootstrap-env | `.env` (self-contained infra) or the module's `domain`/TLS variables + re-apply | env only (no `instance.yaml` path) — **unchanged, out of scope for D1** |
| `tls_mode` / Caddy TLS | bootstrap-env | the module's `tls_mode` variable + re-apply | Terraform-driven compose overlay selection — **unchanged, out of scope for D1** |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`, `KEBOOLA_STORAGE_TOKEN`, `JWT_SECRET_KEY`, `SESSION_SECRET`, `POSTGRES_PASSWORD` | secret-manager | Secret Manager version + re-apply (or hand-edit `.env` for self-contained infra) | env only — **unchanged, out of scope for D1** |
| `chat.provider` (`AGNES_CHAT_PROVIDER`) | bootstrap-env | `.env` or the module's per-VM `chat_provider` field + re-apply; `/admin/server-config` also writes `instance.yaml`, but env still wins | env > `instance.yaml` > default — **deliberately excluded from D1**: it pins deployment-provisioned backing (the apps-runner sidecar), not a pure presentation choice |
| Per-connection settings for derived sources (Snowflake / BigQuery / Databricks rows) | bootstrap-env / `instance.yaml` (mixed, no single connection model yet) | `/admin/server-config` writes `instance.yaml`; some credentials are env-only | see `docs/DATA_SOURCES.md` — **unchanged, see D2** |
| `access.super_admins`, `access.super_admin_enabled` | nobody but the operator: no environment variable and no API writes them, by design | edit `instance.yaml` on disk (`/data/state/instance.yaml` on a fleet VM); read on every call, so no restart. See [Super admin mode](#super-admin-mode-accesssuper_admins-and-accesssuper_admin_enabled) | `instance.yaml` only; the mode applies only with the switch on, at least one email listed and the Postgres backend |

---

## Per-instance knob reference

Every resolver lives in [`app/instance_config.py`](../app/instance_config.py).
Set the env var in `.env`/Terraform, or the YAML path in `instance.yaml`.

### Branding & UI

| Knob | Env override | `instance.yaml` path | Default | Resolver |
|------|--------------|----------------------|---------|----------|
| Stable per-instance identifier (`generated_for.instance_id` in `GET /api/library`) — an explicit value wins when set; otherwise a persisted id under `${STATE_DIR}/.instance_id`, generated once and reused forever | `AGNES_INSTANCE_ID` | `instance.id` | persisted, auto-generated | `get_instance_id()` |
| Instance slug: the short machine name of the instance (lower-case letters, digits and hyphens, starting with a letter, at most 63 characters). Vertex AI calls carry it as the `agnes_instance` label; it depends on neither product events nor the ops export. `POST /auth/llm/provision` sets it from `instance_slug`. An invalid value is refused on save and ignored when read | — | `instance.slug` | `""` (unset: `product_events.instance_slug`, else the public host) | `get_instance_slug()`, every call |
| Deployment display name (page titles, email subjects) | — | `instance.name` | `AI Harness`, or the instance brand if `instance.brand` is customized (#2596) | `get_instance_name()` |
| Header subtitle | — | `instance.subtitle` | `""` | `get_instance_subtitle()` |
| Operator credit in the page footer, rendered as "Deployed by {value}". Unset = the footer omits the line entirely (the product name + build on the left always render) | `AGNES_INSTANCE_COPYRIGHT` | `instance.copyright` | `""` (no attribution) | `get_instance_copyright()` |
| The organization's own privacy policy URL. When set, the public, unauthenticated `/privacy` route redirects there instead of rendering the built-in page — Agnes is self-hosted, so the operator running the instance is the data controller, not the vendor. An `http(s)` URL or a relative link; any other scheme (`javascript:`, `mailto:`, ...) is refused | `AGNES_PRIVACY_POLICY_URL` | `instance.privacy_policy_url` | unset (built-in page renders) | `get_privacy_policy_url()` |
| Product brand string (hero copy, CTAs, setup script) | `AGNES_INSTANCE_BRAND` | `instance.brand` | `Agnes` | `get_instance_brand()` |
| Short brand for mid-sentence body copy; when it differs from the full brand, the `/home` hero appends "Call me {short}." | `AGNES_INSTANCE_BRAND_SHORT` | `instance.brand_short` | derived (= `instance.brand`) | `get_instance_brand_short()` |
| Inline `<svg>` logo for the header brand slot | `AGNES_INSTANCE_LOGO_SVG` | `instance.logo_svg` | `""` (text brand) | `get_instance_logo_svg()` |
| Inline `<svg>` brand MARK for slots a lockup doesn't fit (rail collapsed to 56px, the chat landing hero), or an `<img>` tag with an embedded image; a PNG or SVG file an admin uploads in Instance settings is stored as such a tag, so its scripts never run. Gradients and filters referenced by `url(#id)` are fine: each render site suffixes the referenced ids, so the copies on one page never resolve to each other | `AGNES_INSTANCE_LOGO_MARK_SVG` | `instance.logo_mark_svg` | `""` (initial derived from the brand) | `get_instance_logo_mark_svg()` |
| Favicon href (`<link rel="icon">`). A `data:` URI or absolute URL is used as-is; an admin uploads a PNG, ICO or SVG file in Instance settings, stored as a `data:` URI of at most 50 KB; anything else is resolved as a static asset under `app/web/static/` (same cache-busting `static_url()` every other asset gets) | `AGNES_INSTANCE_FAVICON` | `instance.favicon` | `img/agnes-orb.png` (resolved via `static_url()`) | `get_instance_favicon()` |
| Experience preset — retired (Wave 0, 2026-08) and no longer offered anywhere: the resolver returns `redesign` unconditionally, the switch-registry entry and the `/admin/server-config` field are gone, and a configured key/env is ignored (a value other than `redesign` also logs a one-time startup warning). Still supplies the DEFAULTS of `instance.theme` and `features.stack_auto_membership`; per-knob settings win | `AGNES_INSTANCE_EXPERIENCE` (ignored) | `instance.experience` (ignored) | `redesign` (always) | `get_experience()` |
| UI theme/palette (`blue`/`navy`/`dark`/`auto`/`paper`) — still a live, independent axis; an explicit choice always wins | `AGNES_INSTANCE_THEME` | `instance.theme` | `paper` (explicit `blue`/`navy`/`dark`/`auto` still wins) | `get_instance_theme()` |
| Chrome layout — retired (Wave 0, 2026-08): the rail chrome (fixed left sidebar) is the only chrome; `topnav` no longer exists. A configured value is tolerated but inert — ignored (a value other than `rail` also logs a one-time startup warning) | `AGNES_UI_LAYOUT` (ignored) | `instance.ui_layout` (ignored) | `rail` (always) | `get_ui_layout()` |
| Nav-chrome variant (`rail`/`topbar`) — a separate, live axis from the retired `ui_layout` above; setting this never reopens `ui_layout`. An unrecognised value falls back to the default | `AGNES_NAV_STYLE` | `instance.nav_style` | `rail` | `get_nav_style()` |
| Brand file — a JSON brand (`app/brand_assets/brand.schema.json`) that recolors the chrome and supplies the default nav style from its `shell`. Explicit `theme:` keys and `instance.nav_style` win over it; unset means the bundled look exactly as before. Relative paths resolve against `CONFIG_DIR`. See [`branding.md`](branding.md) | `AGNES_BRAND_FILE` | `instance.brand_file` | unset (bundled `app/brand_assets/agnes-paper.json`, which emits no overrides) | `app.branding.get_brand()` |
| Draw the Marketplace, Data Packages and Memory rows as their own rail entries beside Library. `false` (default): the three sections stay reachable at `/library?scope=available`, `?section=data_package` and `?section=memory_domain`, and the Library row highlights for all three instead of lighting nothing | `AGNES_RAIL_LIBRARY_BANDS` | `library.rail_bands` | `false` | `get_rail_library_bands_enabled()` |
| Named browse destinations instead of a single Library: the rail draws Marketplace, Data Packages, Memory and Activity center as their own pages instead of Library bands / a hidden profile-menu page. `false` (default): the rail and `/library` render exactly as they do today. Wins over `rail_library_bands` when both are on | `AGNES_NAMED_BROWSE_DESTINATIONS` | `instance.named_browse_destinations` | `false` | `get_named_browse_destinations_enabled()` |
| Opt-in leaderboard on the Activity center (`/me/activity`): ranks people by tokens used over the chosen period (then prompts, then active days) with per-team tokens and participation (teams from groups, or from the imported directory when `instance.activity_leaderboard_teams` is `directory` and the `directory` switch is on), plus, while the rollout switch `features.activity_skills` is on too, a Skills section: the top skills by invocations among those at least 3 people used, with their author, and new and updated skills per week with the top contributors. Names colleagues, so `false` (default) renders no such section at all; the personal activity strip is unaffected. Never shows anyone's prompt text | `AGNES_ACTIVITY_LEADERBOARD` | `instance.activity_leaderboard` | `false` | `switch_value("activity_leaderboard")` |
| Show helped counts on person cards while the rollout switch `features.people` is on: how many people confirmed someone's help in the last 90 days. `false` hides every helped count on the instance (`helped_count` is `null` on `GET /api/directory/person`); the Help Records themselves stay. Editable in Instance settings, read on every call | — | `capabilities.help_counts` | `true` | `get_value("capabilities", "help_counts")` in `src/people/switch.py::help_counts_shown` |
| IdP directory sync: people are read from the identity provider whose Group Source the instance already uses, in two ways. Each group refresh also writes that person's profile (Okta from what it already reads, Entra from the same call, Google with one `users.get`), and a scheduled company-wide pass lists everyone, adds people who never signed in, follows renames and departures, pairs people by the provider's id, then email, then alias, and fills what an import or admin edit leaves empty, into the sources `sync:entra`, `sync:okta` and `sync:google`. Needs `User.Read.All` (Entra), `okta.users.read` (Okta) or `admin.directory.user.readonly` (Google), and keyless Google also needs Service Account Token Creator on the service account itself. A missing permission is reported per provider and part (`groups`, `people`) in plain words: what still works, the permission, where to grant it, what stops without it. Takes effect only while the rollout switch `features.people` is on. While it is off, nothing extra is read, `GET /api/admin/directory/sync` and `POST /api/admin/directory/sync/run` answer `409 directory_sync_off`, and the MCP tools answer the same; with `people` off they answer `409 people_disabled`. Read on every call | — | `directory.sync.enabled` | `false` | `get_value("directory", "sync", "enabled")` in `src/directory/sync.py::directory_sync_enabled` |
| Days a person the provider reports as having left stays in the chart, counts and search before they drop out of them (their records are kept). `0` drops them on the next sweep. Read on every call | — | `directory.sync.departure_grace_days` | `30` | `get_value("directory", "sync", "departure_grace_days")` in `src/directory/sync.py::departure_grace_days` |
| Per identity provider (`entra`, `okta`, `google`) of the directory sweep: `kind` (`idp:entra`, `idp:okta` or `idp:google`), an optional `base_url` (https only, an optional path prefix, checked at save time and again by the outbound SSRF guard, which is unchanged) for a sovereign cloud, a custom domain or a test double, `login_url` (Entra, when sign-in is on another host than `base_url`); both apply to the company-wide pass and to photos, never to the clients that decide sign-in access, and with either set the group refresh reads no profiles; a custom Google `base_url` needs a stored service account key (keyless answers `not_configured`), and `interval_minutes` between sweeps (`60`, `360` for Google, 5 to 10080). The main source of people and the source order, providers included, live on the source rows and are set in Directory > Sources. A provider with a Group Source and no entry sweeps with the defaults. Read on every call | — | `directory.sources.<provider>` | `{}` | `source_settings()` in `src/directory/sync.py` |
| Per SCIM source (any name that is not an identity provider): `kind` (`scim`) and `rate_limit_per_minute` (600); its place in the source order is set with `PATCH /api/admin/directory/sources/{source}`, not here. A SCIM source has no secret in the vault; its bearer token is issued with `POST /api/admin/directory/sources/{source}/scim-token`. Added with `POST /api/admin/directory/sources`, read on every call | — | `directory.sources.<name>` | `{}` | `hr_settings()` in `src/directory/sources/hr.py` |
| Working hours (Monday to Friday in the addressee's time zone) after which an unanswered agent question to the agent's owner goes to the agent's backup, then up the owner's manager line, while `features.people` is on. Editable in Instance settings, read on every call | — | `people.handover_after_hours` | `4` | `get_value("people", "handover_after_hours")` in `src/agent_tasks/handover.py` |
| Groups (names or ids) whose members the People section leaves out while `features.people` is on: they are not listed by `GET /api/directory/people`, not counted by `GET /api/directory/units`, and `GET /api/directory/person` about them answers `404 directory_person_not_found` to everyone else; their own card carries `hidden_from_listing: true`. For external guests, for example. Editable in Instance settings, read on every call | — | `people.hidden_groups` | `[]` | `get_value("people", "hidden_groups")` in `src/people/hidden.py` |
| Groups (ids or exact Group Keys) that the People section does not show while `features.people` is on: they are not listed by `GET /api/directory/groups`, not shown as chips on a person, and `GET /api/directory/groups/{group_id}` answers `404 people_group_not_found` for them; an admin with admin rights active still sees them marked `unlisted`. Their members stay listed, unlike `people.hidden_groups`. Editable in Instance settings, read on every call | — | `people.unlisted_groups` | `[]` | `get_value("people", "unlisted_groups")` in `src/people/groups.py` |
| Stack membership mode (auto-membership vs. the classic subscribe model); an explicit `false` still wins over the default | `AGNES_STACK_AUTO_MEMBERSHIP` | `features.stack_auto_membership` | `true` (explicit `false` still wins) | `get_stack_auto_membership()` |
| Analyst workspace folder name (`~/<name>`; ASCII letters, digits, `.`, `_` and `-` only, at most 64 — the install guide prints it unquoted in shell commands, so anything else is not used) | `AGNES_WORKSPACE_DIR_NAME` | `instance.workspace_dir` | derived from brand (non-alphanumerics stripped) | `get_workspace_dir_name()` |
| The one word an analyst types to open that workspace — what `agnes init` installs as a launcher and what the install guide tells them to type. Derived, not configurable: the folder name stripped to lowercase alphanumerics, plus an `ai` suffix when the word would shadow a shell built-in or the `agnes`/`claude` binaries. Shared with the CLI via `src/launcher_word.py` | — (derived) | — (derived) | derived from the workspace folder name | `get_workspace_launcher_word()` |
| Operator-injected HTML/JS blocks (analytics, widgets) | — | `instance.custom_scripts` | `[]` | `get_custom_scripts()` |
| Expose the authoring Studio (`/admin/studio*` incl. the admin moderation queue, plus the public suggestion API). `false` hides the nav/palette entries, redirects the routes home, and 403s the suggestion API. **Default flipped to `false`** when the admin cleanup retired the surface — the Library builders (`/library` → "+ New") do the same authoring jobs; the pages are intact, so `true` restores all of it | `AGNES_STUDIO_ENABLED` | `studio.enabled` | `false` | `get_studio_enabled()` |
| Expose in-product news: the `/admin/news` editor, the `/news` reader, the `/home` "What's new" strip and their rail/palette entries. UI only — `/api/admin/news/*` keeps serving and a published version is preserved, so re-enabling restores the surface with its content | `AGNES_NEWS_ENABLED` | `features.news_enabled` | `false` | `get_news_enabled()` |
| Expose Agnes features: the product pages that explain what Agnes can do (`/features`) and the timeline of what is new (`/features/whats-new`), reached from the Help menu, plus `/api/agnes-features*`. `false` makes the pages and the API answer 404 and Help keeps pointing at the documentation and the changelog. See [`feature-flags.md`](feature-flags.md) | — | `features.agnes_features` | `false` | `get_agnes_features_enabled()` |
| Expose workflows: write, validate, save and read declarative workflows stored as Artifacts, through `/api/workflows*`, `agnes workflow` and the `workflow_*` MCP tools, with every workflow capability: email, Jira, data and web reads, rework loops, other people's agents and phone calls, each of which still needs its own configuration (a mail relay, a connection, `voice.enabled` with Twilio). `false` makes every route answer 404 and hides the tools. See [`workflows.md`](workflows.md) | — | `features.agent_workflows` | `false` | `src.workflows.exposure.visible()`; works: `get_agent_workflows_works()` |
| Run workflows without showing them: the engine, schedules, actions and signed triggers work while `features.agent_workflows` is off. Non-admins get 404 on every workflow surface; admins see only Service Workflows and may create and operate them. See [`workflows.md`](workflows.md#engine-only-agent_workflows_engine) | — | `features.agent_workflows_engine` | `false` | `src.workflows.exposure.mode()` |
| Let agents read hosted data apps through their declared views and actions, open a hosted app inside Agnes at `/apps/view/{slug}` (the page frames the app, with the Ask Agnes bar and its side panel) and pin an app or one page of it to the left rail (`/api/nav-pins`). `false` makes the API routes answer 404 `agent_data_app_access_disabled`, the in-Agnes page show Not found, and hides the entry points. See [`feature-flags.md`](feature-flags.md) | — | `features.agent_data_app_access` | `false` | `get_agent_data_app_access_enabled()` |
| Minutes during which a repeat of the same app error, failed wake or failed deploy with the same error alerts Telegram, Slack and webhooks only once; a failed deploy still reaches the Agnes bell every time while the bell is on for the app. Whole minutes from 1 to 10080; anything else falls back to the default. See [`feature-flags.md`](feature-flags.md) | — | `data_apps.alerts.cooldown_minutes` | `60` | `get_data_app_alert_cooldown_minutes()` |
| How many test alerts an app owner can send per app per hour. Whole numbers from 1 to 1000; anything else falls back to the default | — | `data_apps.alerts.tests_per_hour` | `10` | `get_data_app_alert_tests_per_hour()` |
| Reply address for workflow emails: an address containing `{token}`, such as `agnes-replies+{token}@example.com`, delivered to the reply mailbox. Empty: no reply address, replies cannot be read | — | `workflows.email_reply_address_template` | empty | `get_value("workflows", "email_reply_address_template")` |
| Trusted `authserv-id` of the reply mailbox's mail server: a reply is accepted only when the topmost `Authentication-Results` header with this id reports `dmarc=pass`. Empty: no reply is accepted | — | `workflows.email_trusted_authserv_id` | empty | `get_value("workflows", "email_trusted_authserv_id")` |
| Reply mailbox credentials (IMAP host, port, username, password, folder), a write-only vault secret `workflows/reply_mailbox` set with `agnes workflow reply-mailbox set|check|clear` or `PUT /api/admin/workflows/reply-mailbox` | — | vault `workflows/reply_mailbox` | unset | `system_secrets_repo().get("workflows/reply_mailbox")` |
| Confluence import: the client id of the Atlassian OAuth 2.0 (3LO) app; its callback URL is the public URL plus `/api/knowledge-imports/confluence/callback`. Empty: only the API token path connects. Needs `features.confluence_import` | — | `knowledge_import.confluence.client_id` | empty | `get_value("knowledge_import", "confluence", "client_id")` in `src/knowledge_import/settings.py` |
| Confluence import: the one Confluence Cloud site this instance may connect to, a hostname such as `name.atlassian.net`. Empty: every connection, OAuth and API token, is refused | — | `knowledge_import.confluence.allowed_site` | empty | `get_value("knowledge_import", "confluence", "allowed_site")` in `src/knowledge_import/settings.py` |
| Confluence import: the OAuth client secret, a write-only vault secret `confluence_import/client_secret` set from the Import knowledge panel or `PUT /api/knowledge-imports/confluence/client-secret` | — | vault `confluence_import/client_secret` | unset | `system_secrets_repo().get("confluence_import/client_secret")` |
| Confluence import: days after connecting at which an import is closed and its credentials wiped, whatever its activity (job `knowledge-import-sweep`, hourly) | — | `knowledge_import.credential_max_age_days` | `14` | `get_value("knowledge_import", "credential_max_age_days")` |
| Confluence import: days a closed import is kept before it is deleted | — | `knowledge_import.retention_days` | `90` | `get_value("knowledge_import", "retention_days")` |
| Confluence import: the most items one inventory stores. At the limit the inventory ends and its report says it is incomplete | — | `knowledge_import.max_items` | `250000` | `get_value("knowledge_import", "max_items")` in `src/knowledge_import/settings.py` |
| Confluence import: hours one inventory may run in total from the moment it is started, rate-limit waits included. After that it stops, keeps its checkpoint and can be resumed | — | `knowledge_import.inventory_budget_hours` | `12` | `get_value("knowledge_import", "inventory_budget_hours")` |
| Confluence import: hours one Space import may run in total from the moment it is started, rate-limit waits included. After that it stops and a new run continues with the artifacts not yet imported | — | `knowledge_import.run_budget_hours` | `24` | `get_value("knowledge_import", "run_budget_hours")` in `src/knowledge_import/settings.py` |
| Confluence import: how many artifacts one Space import reads from Confluence and hands over at the same time, and how many page restriction and size checks and page-tree children reads the plan of a Space runs at once, 1 to 16 and never more than `artifacts.limits.max_concurrent_imports`. A Confluence rate-limit wait longer than 30 seconds halves it for the next slice of the run; each slice without a 429 raises it by one again. Each thread holds a Postgres connection only while it runs a statement, so with the worker's light slots it shares the process pool (`AGNES_PG_POOL_SIZE` + `AGNES_PG_MAX_OVERFLOW` - 2 connections off the event loop, 13 by default); keep `knowledge_import.concurrency` + `worker.light_concurrency` within it or raise the pool | — | `knowledge_import.concurrency` | `4` | `get_value("knowledge_import", "concurrency")` in `src/knowledge_import/settings.py`, at the start of every slice of a run |
| Worker: how many light-lane jobs (artifact imports, Confluence Space imports and most scheduled maintenance) one worker process runs at the same time, 1 to 16; an invalid value falls back to 2. Read each time a light job is claimed, so a change applies without a restart. A Confluence Space import holds one light slot while its artifacts are imported in the others | — | `worker.light_concurrency` | `2` | `get_value("worker", "light_concurrency")` in `app/worker/runtime.py::light_slots`, each time a light slot claims |
| Reader page tree: the most pages the sidebar lists at once; a larger tree keeps the open page, its ancestors and its children | — | `knowledge_import.page_tree_max_nodes` | `150` | `get_value("knowledge_import", "page_tree_max_nodes")` in `src/knowledge_import/settings.py` |
| Confluence import: the most pages one imported artifact holds; a page with more pages under it becomes a nested Space | — | `knowledge_import.artifact_max_pages` | `100` | `get_value("knowledge_import", "artifact_max_pages")` in `src/knowledge_import/settings.py` |
| Confluence import: how deep imported Spaces nest, the top Space counting as 1; at the limit a large subtree stays one artifact | — | `knowledge_import.space_max_depth` | `3` | `get_value("knowledge_import", "space_max_depth")` in `src/knowledge_import/settings.py` |
| Confluence import: words that flag a group for review in the inventory report, matched anywhere in the group name, case-insensitive. Empty flags nothing | — | `knowledge_import.review_group_patterns` | empty | `get_value("knowledge_import", "review_group_patterns")` |
| Expose metric governance: metric approvals and owners, the Metrics catalog (`/metric-catalog`) and verified numbers from metrics in Artifacts. `false` makes the catalog pages and the approval and owner APIs answer 404 and restores the `All metrics` tab of `/semantic-layer`. See [`feature-flags.md`](feature-flags.md) | — | `features.metric_governance_enabled` | `false` | `get_metric_governance_enabled()` |
| Expose the company decision log: binding decisions recorded by people with decision rights on a memory domain and delivered to agents as authority. `false` makes the decision API answer 404 and hides the `decisions_list` and `decision_get` MCP tools. Postgres-only. See [`feature-flags.md`](feature-flags.md) | — | `company_decisions.enabled` | `false` | `get_company_decisions_enabled()` |
| Largest size, in tokens, of the company decisions file delivered to an agent (`.claude/rules/km_decisions.md`). Decisions that do not fit are listed by title, then counted. Clamped to 500 to 50000 | — | `company_decisions.bundle_token_budget` | `4000` | `get_company_decisions_bundle_token_budget()` |
| One memory budget per chat session, in tokens (about four characters each), shared by the organisation's items, the person's notes and the agent's notes; `rules_share_organisation`, `rules_share_personal` and `rules_share_agent` (defaults 0.4, 0.4, 0.2) split it, normalised to sum to 1, and a share one part leaves unused goes to the others. `rules_share_repository` (default 0.5) is the part of the personal share notes drawn from the person's Personal Knowledge Repository may take; the rest stays for the notes they saved themselves. Values outside the ranges (total 0 to 200000, shares 0 to 1) are refused when saved in Instance settings or through `POST /api/admin/server-config`; a value edited directly in `instance.yaml` is clamped | — | `memory.rules_budget_tokens` | `15000` | `get_memory_rules_budget()` |
| Suggest a memory note for everyone without giving it up: the owner sends a general version drafted from the note, only that text reaches the organisation's reviewers, and the note stays. `false` makes promoting and drafting answer 404; suggestions already sent keep being decided and can still be taken back. Postgres-only. See [`feature-flags.md`](feature-flags.md) | — | `memory.promotion_enabled` | `false` | `switch_value("memory_promotion")` |
| How many decision requests one person, or their agents, may file a minute. Clamped to 1 to 120 | — | `company_decisions.request_file_per_minute` | `6` | `get_company_decisions_request_file_per_minute()` |
| Expose the maintained-digests admin PAGE (`/admin/knowledge-digests`) and its nav row. Deliberately narrow: `/api/admin/knowledge-digests/*`, `agnes admin digest`, the digest scheduler job and `agnes pull`'s digest delivery are untouched, so an instance keeps running digests headlessly while the page is hidden | `AGNES_KNOWLEDGE_DIGESTS_ENABLED` | `features.knowledge_digests_enabled` | `false` | `get_knowledge_digests_ui_enabled()` |
| Expose the paste-a-SKILL.md publish page (`/admin/contribute-skill`), the landing target for an external "Load skill to Agnes" button. While off, the page redirects home, so a stale external button cannot publish past it; the Library's skill builder is the supported path | `AGNES_CONTRIBUTE_SKILL_ENABLED` | `features.contribute_skill_enabled` | `false` | `get_contribute_skill_enabled()` |
| Expose the Moderation & Trust hub (`/admin/store`) and its nav + palette entries. Its three zones each have a nearer door — Submissions is its own nav row, curation is `/admin/marketplaces`, verification has `store.verification_enabled` — so the page was a landing spot for links already in the column. UI only: the store APIs and `/api/admin/share-requests*` keep serving | `AGNES_STORE_MODERATION_ENABLED` | `features.store_moderation_enabled` | `false` | `get_store_moderation_enabled()` |
| Expose the unattended ANALYST onboarding layer: the three guided coach-mark tours (the welcome walkthrough on `/chat`, the `/agents` and Connect cards) and the analyst checklist card in the rail foot, with its popover, its replay control and the Help menu's "Restart getting started" entry. **On by default** — a kill switch for a surface every instance already has, so an upgrade changes nothing. The ADMIN setup chain is a separate card and stays. UI only: `/api/chat/journey` keeps serving and keeps recording steps, so re-enabling resumes every user where they were. The chat's greeting and the empty-Stack data-package recommendation are outside the switch | `AGNES_ONBOARDING_ENABLED` | `features.onboarding_enabled` | `true` | `get_onboarding_enabled()` |
| Show the Home page at `/dashboard` and its rail item: what needs you, your agents' reports, recent chats and artifacts, and pinned live-data numbers. With Home enabled, the sidebar leads with one "Ask or search" field, then Home. The field replaces New chat and Search. The sidebar groups its rows and moves Wallet into the account menu. Off: `/dashboard` redirects to Chat (or the Library without a chat grant) and `/api/me/home/*` answers 404. Pins and layouts need a Postgres-backed instance. See [`feature-flags.md`](feature-flags.md) | — | `features.home_dashboard_enabled` | `false` | `get_home_dashboard_enabled()` |
| Give named agents a glass-bot look: a colour and shape that tell them apart, chosen by Agnes and changeable by the owner. Off: the avatar routes answer 404 and agent payloads carry no `avatar`. Needs agent profiles on: while they are off, avatars keep the classic style. Owner choices are stored on Postgres only. See [`feature-flags.md`](feature-flags.md) | — | `features.agent_glass_avatars_enabled` | `false` | `app.agent_looks.avatars_enabled()` |
| Show the "What Agnes knows" map of the Knowledge Graph at the top of the Library's All view. Needs `graph` on; hides itself while the graph is empty. UI only. See [`feature-flags.md`](feature-flags.md) | — | `features.library_knowledge_map` | `false` | `get_library_knowledge_map_enabled()` |
| Fold Apps into Artifacts: `/apps` opens Artifacts filtered to apps, the Apps sidebar row hides, and Artifacts gets Kind and Hosting filters. Needs Artifacts and data apps on. Off: `/apps` keeps its own page. See [`feature-flags.md`](feature-flags.md) | — | `features.artifacts_apps_merged_enabled` | `false` | `get_artifacts_apps_merged_enabled()` |
| Show the Plugins page for skills, plugins and connections, with the Library keeping data and knowledge; old Library and `/marketplace` links open Plugins. Ignored while `named_browse_destinations` is on. Off: `/plugins` opens the Library. See [`feature-flags.md`](feature-flags.md) | — | `features.plugins_destination_enabled` | `false` | `get_plugins_destination_enabled()` |
| Show Knowledge in the menu, with definitions, decisions and company memory in one place and the Library slimmed to data and files; old Decisions, Memory and Semantic layer links open the matching tab. Off: `/knowledge` is not reachable. See [`feature-flags.md`](feature-flags.md) | — | `features.knowledge_enabled` | `false` | `get_knowledge_enabled()` |
| Open artifacts in the in-app viewer (a slim bar, the page on a full canvas, Comments and Details beside it, a settings sheet) and offer the web editor's entry from it. Off: an artifact opens on the classic detail page. See [`feature-flags.md`](feature-flags.md) | — | `features.artifact_viewer` | `false` | `get_artifact_viewer_enabled()` |
| Ask before a dialog or side panel with typed input is dismissed (Escape, a click outside, its close button) or the browser tab closes. Off: they close at once. See [`feature-flags.md`](feature-flags.md) | — | `features.unsaved_changes_guard` | `false` | `get_unsaved_changes_guard_enabled()` |
| Show an app's state in Admin → Apps with the shared status marks; a running app stays unmarked. Off: the coloured state badges. See [`feature-flags.md`](feature-flags.md) | — | `features.admin_apps_status_marks` | `false` | `get_admin_apps_status_marks_enabled()` |
| Let people edit their watch channels: Edit on My watches, and a new receiver URL for a URL channel through the API, CLI and MCP (the channel keeps its id, watches and signing secret). Off: no Edit, and a new URL answers `409 watch_channel_edit_disabled`. See [`feature-flags.md`](feature-flags.md) | — | `features.watch_channel_edit` | `false` | `get_watch_channel_edit_enabled()` |
| Show the Agents page as one flat list: Agnes first with her own conversation, then your agents by their newest message or finished run, with a last-message preview, an unread dot and mark as unread, rename and delete in a row menu. Off: the grouped list with views and filters. See [`feature-flags.md`](feature-flags.md) | — | `features.simple_agents_list` | `true` (since 2026-12-02) | `get_simple_agents_list_enabled()` |
| Expose the Agnes features pages — what Agnes can do and what is new, reached from the Help menu — and their API (`/api/agnes-features*`). **Off by default.** Off: the pages and the API answer 404 and the Help menu keeps pointing at the documentation and the changelog | — | `features.agnes_features` | `false` | `get_agnes_features_enabled()` |
| Expose agent profiles (`/agents` builder, `/api/v1/agents*` management + runtime API, `agnes agent`/`agnes chat` CLI). `false` hides the nav/palette entries, redirects `/agents` home, and 403s the API with `agent_profiles_disabled`; internal mechanisms (default-agent seeding, chat attribution, broker agent policy) keep running and data survives re-enabling. Deliberately not writable via the `/admin/server-config` editor — set the env var (or hand-edit the static `instance.yaml`) and restart | `AGNES_AGENT_PROFILES_ENABLED` | `agent_profiles.enabled` | `true` | `get_agent_profiles_enabled()` |
| Answer the public inbound agent-trigger endpoint (`POST /api/v1/triggers/{trigger_id}/fire`), which starts an unattended agent run from a signed webhook without any session credential. **Off by default** for that reason; while off every fire URL answers `404`, and owners can still create and manage triggers. Needs the Postgres app-state backend and `AGNES_VAULT_KEY`. See [`agents.md`](agents.md) → *Inbound triggers* | `AGNES_AGENT_INBOUND_TRIGGERS_ENABLED` | `agents.inbound_triggers.enabled` | `false` | `get_agent_inbound_triggers_enabled()` |
| Serves the Skills over MCP extension to compatible clients. Turn off to withdraw its catalog and files. | none | `features.mcp_native_skills` | `true` | `switch_value("mcp_native_skills")` |
| Exact skill versions approved by an admin for external assistants. Copy the full key from a skill's detail, then add it under Integrations → MCP access. Remove the key to stop serving that version. Each request still checks the caller's access. | none | `mcp.native_skill_approvals` | `[]` | `native_skill_approvals()` |
| Allowed MCP OAuth redirect-URI prefixes, read on every registration, authorization and consent submission. Absent uses the built-in Claude, VS Code, ChatGPT, Cursor, Google Antigravity, Gemini Enterprise and Vertex AI Search callback list; an explicit list replaces it, and `[]` permits only loopback; a value that is not a list also permits only loopback. Scheme, host and port must match; a path ending in `/` admits paths with that prefix, other paths match exactly. HTTP(S) loopback (`127.0.0.1`, `::1`, `localhost`, any port and path) is always allowed. Editable live in `/admin/server-config`. | none | `mcp.oauth_redirect_uri_allowlist` | built-in callback list | `get_mcp_oauth_redirect_uri_allowlist()` |
| Show setup for MCP clients that reach Agnes from their vendor's cloud (the Claude connector for claude.ai and Claude desktop, and ChatGPT). `false` hides only those, for a VPN/intranet-only instance they can never reach; in-network setups stay. UI only: the MCP protocol endpoints (`/api/mcp/http`, `/api/mcp/sse`) keep serving in-network clients regardless. See [`DEPLOYMENT.md`](DEPLOYMENT.md) | `AGNES_MCP_CONNECTOR_UI_ENABLED` | `mcp.connector_ui_enabled` | `true` | `get_mcp_connector_ui_enabled()` |
| Send people who haven't finished setup to the `/connect` page ("Use {brand} in your AI tool") after their first sign-in, instead of `/home#connect`. `false` (default): first sign-in lands on `/home#connect` as before | — | `features.connect_page` | `false` | `get_connect_page_enabled()` |
| Use the saved ontology as a map when a Collection is searched: a question that names an ontology term, or one of its other names, is also searched with those names, the answer lists the terms used, and the workspace prompt names the vocabulary. Nothing is stored per passage and no document is read again when the ontology changes. `true` (default since 2026-12-04). Only terms of models the caller can read are used. `false`: Collections search ignores the ontology | — | `features.ontology_query_map` | `true` | `switch_value("ontology_query_map")` |
| Colour/font override block. Recolors both the legacy `--*` variable family AND, for known keys (`primary`, `background`, `surface`, `border`, `text_primary`, `text_secondary`, `success`, `warning`, `error`), the matching design-system `--ds-*` token — so it rebrands the "paper"/"navy"/"dark" surfaces too, not just the pre-redesign chrome. See `THEME_CSS_VAR_MAP` in `app/instance_config.py` for the full key-by-key mapping | — | `theme` | `{}` | `get_theme()` / `get_theme_css_overrides()` |

### Onboarding & `/home`

| Knob | Env override | `instance.yaml` path | Default | Resolver |
|------|--------------|----------------------|---------|----------|
| Landing route after auth (`/home` vs `/dashboard`) | `AGNES_HOME_ROUTE` | `instance.home_route` | `/dashboard` | `get_home_route()` |
| Offer the org-verification axis on the store/marketplace (Verify / Request changes / Request verification + the Verified marker). Off means the whole vocabulary is hidden — publisher attribution still carries accountability — and every user-authored item stays at Community with no admin action able to move it. | — | `store.verification_enabled` | `false` | `get_store_verification_enabled()` |
| Require an MCP source's `url` to be https to a public, resolvable address. Off by default, which is **not** unguarded: link-local/metadata, multicast and reserved addresses, and cleartext http to a public address, are refused either way. What the default permits is a source on an internal address — an organization's own tool server, a developer's localhost — because those are ordinary deployments. Turn on for instances that only ever talk to third-party MCP services; it makes an intranet source unconfigurable. | `AGNES_MCP_SOURCE_URL_STRICT` | `mcp.source_url_strict` | `false` | `get_mcp_source_url_strict()` |
| Show the "turn on auto-accept mode" install block | `AGNES_HOME_SHOW_AUTOMODE` | `instance.home.show_automode` | `true` | `get_home_automode_visibility()` |
| Show the homepage status frame (sync/sessions/tokens) | `AGNES_HOME_SHOW_STATUS_FRAME` | `instance.home.show_status_frame` | `true` | `get_home_status_frame_visibility()` |
| Operator-authored Overview HTML on `/home` | `AGNES_INSTANCE_OVERVIEW` | `instance.overview` | `""` (hidden) | `get_instance_overview()` |
| Operator-authored Support HTML on `/home` | `AGNES_INSTANCE_SUPPORT` | `instance.support` | `""` (hidden) | `get_instance_support()` |
| Operator-authored preamble injected at the TOP of the `agnes init` install prompt (above `Set up the … CLI`). Empty/unset emits zero lines (default prompt byte-identical). `{instance_brand}` and the other server-side placeholders are substituted, but it must NOT contain a literal `{server_url}` (resolves at click time, not in the preamble) and must NOT reference `{token}` at all (no longer a prompt placeholder — the token is handed off by the install guide's login-token step into `~/.agnes/token`). | `AGNES_INSTANCE_CUSTOM_PREAMBLE` | `instance.custom_preamble` | `""` (no extra lines) | `get_instance_custom_preamble()` |
| Infrastructure/provisioning repo URL (used by operator plugin to name the concrete infra repo for this instance; empty = vendor-neutral OSS default) | `AGNES_INFRA_REPO_URL` | `instance.infra_repo_url` | `""` (unset) | `get_infra_repo_url()` |
| Refresh-cadence string shown in the welcome prompt | — | `instance.sync_interval` | `1 hour` | `get_sync_interval()` |

### Connector pre-provisioning

| Knob | Env override | `instance.yaml` path | Default | Resolver |
|------|--------------|----------------------|---------|----------|
| Shared Google Workspace CLI OAuth client (id/secret/project) | `AGNES_GWS_CLIENT_ID`, `AGNES_GWS_CLIENT_SECRET`, `AGNES_GWS_PROJECT_ID` (legacy — ignored by the bundled `connector-gws` seed; forces a per-analyst `serviceUsageConsumer` IAM grant when consumed) | `instance.gws.{client_id,client_secret,project_id}` | unset | `get_gws_oauth_credentials()` |

### Data source, auth & structural sections

| Knob | Env override | `instance.yaml` path | Default | Resolver |
|------|--------------|----------------------|---------|----------|
| Data source type (`keboola`/`bigquery`/`local`) — the one knob in this table where the overlay wins over env, not the reverse (D1 residual, 2026-08) | `DATA_SOURCE` (fallback only, consulted when `data_source.type` is unset) | `data_source.type` | `local` | `get_data_source_type()` |
| Public base URL (used by Slack bot to mint **absolute** `/slack/bind` magic-link + `/chat` deep links — request-less code paths can't synthesize a base URL otherwise; also the links the chat agent gives people, the issue-report links in operator notifications and the issue connector API, which fall back to the request's host only when this is unset) | `PUBLIC_URL` | `server.public_url` | `AGNES_BASE_URL`, then `SERVER_URL`, each only as an absolute `http(s)://` URL (a bare `host:port` is skipped); unset when none applies (links degrade to root-relative) | `get_public_url()`; issue-report links use `get_public_link_base()`, the first source that is an absolute `http(s)` URL |
| Gateway process origin for a process without the gateway role: its MCP tools' calls to gateway paths go there | — | `server.gateway_url` | unset: `agent_ask` goes to the public URL, other calls stay local; unused on a process that holds the gateway role | `app.roles.gateway_origin()` |
| Inbound Slack transport (`http`/`socket`) | `SLACK_TRANSPORT` | `chat.slack.transport` | `http` | `get_slack_transport()` |
| Chat LLM platform (`anthropic`/`vertex`/`gateway`/`main`) — vertex runs Claude through Google Vertex AI with Google ADC signing at the broker; see [`cloud-chat.md`](cloud-chat.md#llm-provider-google-vertex-ai); gateway sends chat to an Anthropic-compatible gateway the instance's owner runs, see [`llm-routing.md`](llm-routing.md#chat-through-an-llm-gateway); main (set only while `ai_settings_redesign` is on) sends chat to the `ai:` main provider when it is Anthropic or Vertex, with its key or its `ai.vertex.*`, see [`cloud-chat.md`](cloud-chat.md#llm-provider-the-main-provider) | — | `chat.llm.provider` | `anthropic` | `load_chat_config()` |
| Vertex GCP project for chat (required when `chat.llm.provider: vertex`; pinned server-side by the broker) | — | `chat.llm.vertex.project_id` | unset | `load_chat_config()` |
| Vertex region for chat (`global` or a specific region; required when `chat.llm.provider: vertex`) | — | `chat.llm.vertex.region` | unset | `load_chat_config()` |
| Chat LLM gateway address (required when `chat.llm.provider: gateway`): the Anthropic-compatible base URL before `/v1/messages`, its host on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`; its key is the vault row `chat/llm_gateway/api_key` (`agnes admin ai-key set --chat-gateway`), never part of the configuration. Read on every call | — | `chat.llm.gateway.base_url` | unset | `app/chat/llm_gateway.py::resolve()` |
| Named provider chat's Claude calls use as its LLM gateway (with `chat.llm.provider: gateway`): the name of an `openai_compat` entry in `ai.providers` that sets `anthropic_base_url`; chat then uses that address and the provider's own key, and `chat.llm.gateway.base_url` and the chat gateway key are not used. Read on every call | — | `chat.llm.gateway.provider` | unset | `app/chat/llm_gateway.py::resolve()` |
| Vertex model for the chat CLI's background work (reading a web page it fetched and the like), e.g. `claude-haiku-5-5`; blank uses the latest Haiku (the CLI's own default, `claude-sonnet-4-5@20250929`, answers 404 in a project that has not enabled it). Read when a chat session starts; editable in `/admin/server-config` | — | `chat.vertex_background_model` | blank | `vertex_background_model()` |
| Allowed login email domains | — | `auth.allowed_domain` | `[]` | `get_allowed_domains()` |
| Who confirms an admin's CLI elevation (`agnes auth elevate`): `browser` approves it on a page in a signed-in browser session, `self` needs only the CLI sign-in (and also allows the 90-day `agnes init --as-admin` token), `off` refuses (an unquoted YAML `off`, read as false, counts as `off`). An unknown value counts as `browser`. Read on every call | — | `auth.cli_elevation` | `browser` | `app.api.cli_auth.elevation_mode()` |
| Longest elevation the server grants, in minutes, clamped to 5-1440. Read on every call | — | `auth.cli_elevation_max_minutes` | `1440` | `app.api.cli_auth.max_elevation_minutes()` |
| Full auth block | — | `auth` | `{}` | `get_auth_config()` |
| SSRF allowlist — host names that may resolve to a private address on every guarded path: admin URLs routed through the shared validator (marketplace + initial-workspace clone URLs, Keboola `stack_url`, server-config URL fields), the SSO issuer, the MCP source URL policy and the OAuth traffic of an MCP source (discovery, registration, tokens), checked per host on every redirect. Use for an internal git host or MCP server on a private network. Loopback, link-local and metadata addresses stay refused. Edited live in `/admin/server-config` (Server & operations, a confirmed change); the env var of older deployments adds its hosts to the setting. List or comma-string. Empty = guard fail-closed. | `AGNES_SSRF_ALLOWED_HOSTS` (legacy, merged) | `security.ssrf_allowed_hosts` | `""` (fail-closed) | `get_ssrf_allowed_hosts()` |
| Hosted data apps block (`enabled`, `runtime_image`, `subdomain_base`, `default_idle_timeout_s`, `home_number_refresh_minutes`, `default_sleep_mode`, `default_mem_limit`, `default_cpus`, `max_apps_per_user`, `container_pids_limit`, `container_read_only`, `credential_refresh_days`, `credential_expiry_warning_days`) — see [`DEPLOYMENT.md`](DEPLOYMENT.md#data-apps) | — | `data_apps` | `{}` (feature off) | `get_data_apps_config()` |

Hosted-app credentials expire after 365 days. `data_apps.credential_refresh_days` (default 30) sets the renewal window; `data_apps.credential_expiry_warning_days` (default 14) sets the audit-only warning window for credentials that were not rotated. Both are integers clamped to 1–364 days, read on every call and editable in `/admin/server-config`. Automatic redeploy renews only internal non-draft apps whose `agnes-live` branch still points at the deployed commit; drafts, external-repo and linked apps are excluded.

The Code tab limits are `data_apps` keys read on every call, editable in `/admin/server-config`: `code_open_max_bytes` (default 524288, the largest file opened as text), `code_tree_max_entries` (default 5000, files listed before the tree is cut), `code_upload_max_file_bytes` (default 5242880, one uploaded file), `code_upload_max_bytes` (default 26214400, one upload in total) and `code_upload_max_files` (default 500, files in one upload).

`data_apps.max_apps_per_user` (default 3, 1–1000, read on every create and restore) is how many apps one person may own at once; drafts and apps in trash do not count and admins are not limited. Change it in the admin server settings, no restart needed.

`data_apps.max_idle_timeout_s` (default 172800, 60–172800) is the longest idle timeout an app owner may choose, and the `data_app_owner_pause` switch (`features.data_app_owner_pause`, default `true`) is whether an owner may choose pause as the sleep mode; a paused app keeps its memory while asleep. An admin sets either on any app, and an app already above a lowered limit or already in pause mode keeps its setting. Both are read on every change and changed in the admin server settings, no restart needed. `data_apps.stop_paused_after_s` (default 14400, 0–172800) is how long an app asleep in pause mode keeps its memory before the idle sweep removes its container; its next visit starts it again, as in recreate mode, and 0 keeps paused apps paused. An app can carry its own value: an owner may set a shorter one, an admin any. It is read by every sweep and changed in the same server settings (**Free a paused app's memory after**).

`data_apps.trash_retention_days` (default 30, `0` = never, read on every run) is how long an app stays in trash before the daily cleanup deletes it permanently and frees its slug; the cleanup never deletes the data the app collected and only runs on a Postgres-backed instance. Change it in the admin server settings, no restart needed. See [`feature-flags.md`](feature-flags.md).

### Connection ownership (`source_connections` vs `instance.yaml`)

Each of `keboola`/`bigquery`/`snowflake`/`databricks` has a row in the
`source_connections` table (`/api/admin/source-connections`, `agnes admin
connection …`) that is the live source of truth, resolved fresh on every
call — the `data_source.{bigquery,snowflake,databricks}` blocks above are
only consulted as a fallback on an un-migrated instance with no row yet.
`app/connections_seed.py` seeds one such row per type from whatever
`instance.yaml` / env vars are already configured on first boot — a
one-time copy, not a live sync — after which further edits to
`instance.yaml` for a *seeded* type log a deprecation warning and are
otherwise ignored (the row wins). The "Add data source" wizard's Snowflake/
Databricks panes write the row directly, so a saved connection is visible to
every process on the very next call — no restart. See
[`DATA_SOURCES.md`](DATA_SOURCES.md#connection-ownership-source_connections-vs-instanceyaml)
for the per-source table.

### Flea-market upload guardrails

See [`STORE_GUARDRAILS.md`](STORE_GUARDRAILS.md) for the pipeline these tune.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Guardrail block | `guardrails` | `{}` | `get_guardrails_config()` |
| Pipeline enabled (operator intent) | `guardrails.enabled` | `true` | `get_guardrails_enabled()` |
| LLM review model tier | `guardrails.review_model` | `haiku` | `get_guardrails_review_model()` |
| LLM review byte budget (65536 to 1968000) | `guardrails.review_max_bytes` | `262144` | `get_guardrails_review_max_bytes()` |
| Per-submitter blocked-row quota / day | `guardrails.blocked_quota_per_day` | `50` | `get_guardrails_blocked_quota_per_day()` |
| Dry-run LLM reviews per user / hour | `guardrails.dryrun_reviews_per_hour` | `30` | `get_guardrails_dryrun_reviews_per_hour()` |
| Blocked-bundle byte TTL (days) | `guardrails.blocked_bundle_ttl_days` | `30` | `get_guardrails_blocked_bundle_ttl_days()` |
| Stuck-review reaper grace (seconds) | `guardrails.stuck_review_grace_seconds` | `1800` | `get_guardrails_stuck_review_grace_seconds()` |
| Min description chars | `guardrails.min_description_chars` | `60` | `get_guardrails_min_description_chars()` |
| Min slash-command description chars | `guardrails.min_command_description_chars` | `25` | `get_guardrails_min_command_description_chars()` |
| Min distinct words in a description | `guardrails.min_distinct_words` | `5` | `get_guardrails_min_distinct_words()` |
| Min skill/agent body chars | `guardrails.min_body_chars` | `200` | `get_guardrails_min_body_chars()` |
| Skill-lint bloat threshold (chars) | `guardrails.lint_max_body_chars` | `8000` | `get_lint_max_body_chars()` |
| Skill-lint duplicate candidate count | `guardrails.lint_duplicate_top_n` | `5` | `get_lint_duplicate_top_n()` |
| Skill-lint audit min interval (hours) | `guardrails.lint_audit_min_interval_hours` | `144` | `get_lint_audit_min_interval_hours()` |

### Collections search

See `src/ingest/retrieval.py`'s module docstring for the hybrid
lexical+vector ranking this bounds.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Max chunks ranked per `GET /api/collections/search` (or the `/api/knowledge/search` chunk leg) request | `collections.search_max_chunks` | `25000` | `get_collections_search_max_chunks()` |
| Words the second, any-word pass of a Collections search may use, longest first (Postgres only; each word adds one scan to that pass). The default, 8, uses the first eight different words of the question; a lower number, at least 1, keeps the longest of its first 64 different words; common filler words are left out in both cases. Applies to every search that uses the Collections index, including the documents gathered for monitored indicators. Editable in `/admin/server-config` | `collections.search_any_term_max_terms` | `8` | `_any_term_cap()` in `src/repositories/corpus_chunks_pg.py` |
| Minimum content-word score for a passage | `knowledge.retrieval.min_lexical` | `0.3` | `_float_setting("min_lexical")` in `src/ingest/retrieval.py` |
| Minimum cosine for a passage | `knowledge.retrieval.min_cosine` | `0.5` for `bge-m3`, `0.58` for `bge-small` | `_float_setting("min_cosine")` in `src/ingest/retrieval.py` |

Above the cap, the search runs over a SQL-side lexical prefilter + `LIMIT`
instead of every chunk in the caller's accessible collections, and the
response carries `truncated: true`; a query with no usable (non-stopword)
term to prefilter on is refused with a `422 search_query_too_broad` rather
than silently ranking an arbitrary `LIMIT`-sized slice. At or under the cap,
behavior is unchanged. `0` has no "unlimited" meaning here (unlike the
retention knobs below) — a non-positive value clamps to `1`.

### Artifact search models

Semantic artifact search (rollout switch `better_search`, see
[`artifacts.md`](artifacts.md)) calls two model servers, typically vLLM on the
instance's own network. All keys live in the `search:` section, are editable in
`/admin/server-config` (Integrations → Artifact search) and are read on every
call through `src/artifacts/search_models.py`. With `search.embeddings.url`,
`.provider` and `.model` all empty, search ranks by meaning with the model built into the image
(`search.embeddings.builtin_model`: `bge-small`, 384 dimensions and English only, or `bge-m3`, 1024 dimensions and many languages, about 10 times slower on a CPU; unset, it is `bge-small` while the rollout switch `bge_m3_default` is off and `bge-m3` once it is on; on the CPU; re-ranking only when
`search.reranker.*` is set); with only an address or only a model set, search stays word matching. The address is `url` when it is not empty, else the `base_url` of the named provider in `provider`, plus `/embeddings` (`/rerank` for the re-ranker).
The same source (the endpoint when `url` and `model` are set, else the built-in model) embeds Collections and artifacts, so one instance runs one model for them. Collections follow the endpoint with no switch (on an instance that already holds vectors of the built-in model, after the endpoint's vectors are filled in, see below); only artifact search waits for `better_search`. Personal and derived text (notes in the knowledge repository, corporate memory, session analysis) is always embedded by the built-in model in the process, so it never leaves the instance; with an endpoint of another vector length those vectors are not comparable with Collections vectors, which is intended. Changing
`builtin_model` builds the vectors of the new model in the background beside the stored ones; search keeps using the stored model until every source (Collections chunks, corporate memory notes, artifact sections and session facets) holds the new model's vectors, then switches in one step and drops the old vectors. The old Collections chunk and note vectors go in batches of 2000 rows, for about 20 s per run of the Collections embedding job and with the same rest between runs, and only for a text that already has its new vector, starting with the first run of the job after the switch is a minute old, so that a process holding the old model for up to 30 s does not lose its vectors; the freed space is reused by Postgres after vacuum, and the files shrink only after a `VACUUM FULL` or a rewrite of the table; the job records when it is done, so an idle instance pays two small reads per run. Switching back to the old model before that point keeps the old vectors and discards the partial new ones; switching back after it embeds the old model again from the start. Setting a custom embeddings endpoint (`embeddings.url` and `.model`) on an instance whose Collections vectors come from the built-in model works the same way for Collections: search and new uploads keep the built-in model while the Collections embedding job sends the stored chunks to the endpoint, in id order, from a saved position, and stores the new vectors beside the old ones; Collections switch when a whole pass finds at most 2000 chunks left to embed, and the job then waits ten minutes and keeps going until a pass finds none. Nothing is overwritten or deleted, so clearing `embeddings.url` and `.model` returns Collections to the built-in vectors at once (chunks that have none are embedded again by the built-in model, in the background), and chunks added or ingested again during the last pass rank by words only until the job reaches them. Artifacts do not wait: they follow the endpoint at once, and notes, session analysis and corporate memory stay on the built-in model. An instance without the built-in model, with no stored built-in vectors, or that already used an endpoint switches at once. Changing the endpoint's model or revision at the same vector length embeds nothing again; another length switches at once and the job embeds the chunks again. Before an instance with more than a million chunks gets an endpoint, see [Moving Collections to a model server](DEPLOYMENT.md#moving-collections-to-a-model-server). On the CPU the background jobs work in small steps and leave the CPU to the app between them: Collections chunks are embedded 8 at a time in runs of up to 60 s, each followed by a rest that keeps the CPU seconds used (run time times the encoder threads) to `search.embeddings.background_cpu_percent` of one CPU on average (default 25, so a rest of three times a one-thread run), artifact sections are indexed in runs of about 120 s with the same rest before the next run, and a sweep asked for during that rest waits for it, and session analysis embeds for about 300 s per run (it stops when the next slice is expected, from the last one, to pass it). A large collection therefore needs hours to days on `bge-m3`, not minutes. Move to `bge-m3` one instance at a time and watch the CPU of the app container before the next.
The frozen DuckDB backend always uses `bge-small`.
`search.embeddings.model_revision` also applies to the built-in model: change it after an
image update that ships new weights under the same name, and artifacts are indexed again. Both URLs, and the `base_url` of a picked provider, must name a host in
`AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, the allowlist `ai.base_url` uses, checked
on save and before every call. The `vector` extension is optional: the
migration creates it when it can; without it the section vectors are stored as
arrays and each app process ranks them in memory, up to
`search.memory_max_sections`.

| Knob | `instance.yaml` path | Default |
|------|----------------------|---------|
| Search model: a built-in model of the image (`bge-small` or `bge-m3`), or `keboola-gpu`, which is never stored here and instead copies the preset below into the endpoint and re-ranker settings | `search.embeddings.builtin_model` | empty: `bge-small`, or `bge-m3` with the switch `bge_m3_default` on |
| Keboola GPU preset, written by whoever runs the server: `embeddings_url` and `embeddings_model` (required), `dimensions`, `reranker_url` and `reranker_model` (together or not at all), `reranker_prompt_template`, `timeout_ms`. Read when `keboola-gpu` is chosen, which also needs the rollout switch `keboola_gpu_search`; the copied values are recorded in `search.keboola_gpu_applied`, written by the server; the access key is the vault row `search/api_key`. See [Keboola GPU](admin/better-search-setup.md#keboola-gpu) | `search.keboola_gpu.*` | empty: the choice is greyed out |
| Share of a CPU the background embedding of stored texts may use on the built-in model, 1 to 100 | `search.embeddings.background_cpu_percent` | `25` |
| Maximum CPU share per background embedding job, 1 to 100. Up to two jobs can run at once. The floor is `background_cpu_percent`. After each run with no task waiting for CPU and no throttling, the share rises by 25 percentage points up to this ceiling. It returns to the floor on the first run with either kind of CPU pressure. Set both limits to the same value to keep the share fixed. | `search.embeddings.background_cpu_percent_max` | the floor (`25`) |
| Embeddings endpoint (OpenAI shape: `POST {model, input: [str]}` answers `data[].embedding`) | `search.embeddings.url` | empty |
| Named provider that serves the embeddings instead of a typed address: the name of an `openai_compat` entry in `ai.providers` with a `base_url` (its `models` may be empty). The address is `base_url` plus `/embeddings` and the key is the vault row `ai/providers/<name>/api_key`, never `search/api_key`; with none stored, no key is sent. A non-empty `url` wins. A missing or unsuitable provider leaves search on words only, never on the built-in model, and a provider search uses cannot be removed or retyped. Its `verify_ssl` setting does not apply to these calls | `search.embeddings.provider` | empty |
| Embedding model, for example `BAAI/bge-m3` | `search.embeddings.model` | empty |
| Optional label of the model's weights; change it when new weights are served under the same name | `search.embeddings.model_revision` | empty |
| Vector length of an endpoint (the built-in model has 384 for `bge-small` and 1024 for `bge-m3`); changing it, the model or the revision re-indexes every artifact; changing only the endpoint address, or moving between an endpoint and the built-in model that has the same model name, vector length and revision, keeps the stored vectors | `search.embeddings.dimensions` | `1024` |
| Wait for a query's embedding, milliseconds | `search.embeddings.timeout_ms` | `300` |
| Sections per embeddings request while indexing | `search.embeddings.batch` | `32` |
| Re-ranking model built into the image, on the CPU, used when the address and model below are empty (`none` or `minilm-multilingual`; about 0.75 s for 10 passages of 400 characters on 4 cores, so raise `search.deadline_ms` above 3000); an endpoint is faster and more accurate | `search.reranker.builtin_model` | `none` |
| Rerank endpoint (vLLM/Jina shape: `POST {model, query, documents: [str]}` answers `results: [{index, relevance_score}]`); with the model empty too, the built-in model above or no re-ranking | `search.reranker.url` | empty |
| Named provider that serves re-ranking instead of a typed address; the rules of `search.embeddings.provider`, with `base_url` plus `/rerank`. A missing or unsuitable provider skips re-ranking | `search.reranker.provider` | empty |
| Rerank model, for example `BAAI/bge-reranker-v2-m3` or `Qwen/Qwen3-Reranker-4B` | `search.reranker.model` | empty |
| Prompt wrapping: `none`, or `qwen3` for Qwen3 rerankers | `search.reranker.prompt_template` | `none` |
| Wait for re-ranking, milliseconds | `search.reranker.timeout_ms` | `800` (`2000` for the built-in model) |
| Results re-ranked | `search.reranker.top_n` | `20` (`10` for the built-in model) |
| Longest passage of each result sent to re-ranking, characters: the title and best section, plus the second-best section when both together fit in this length | `search.reranker.passage_chars` | `1200` (`400` for the built-in model) |
| Whole semantic search budget, milliseconds; past it the search answers with word matching | `search.deadline_ms` | `1500` |
| Failed calls in a row (1 to 100) to one model address before searches stop calling it and use words (the check `agnes admin search-models check` still calls it and shows the pause) | `search.breaker_failures` | `5` |
| Seconds a paused model is skipped; then one call tries it again | `search.breaker_pause_seconds` | `30` |
| Most sections held in the app's memory to rank by meaning on a database without the `vector` extension; above it the search answers with word matching | `search.memory_max_sections` | `200000` |
| Lowest score, 0 to 1, a Nearby artifacts result needs to be shown (the share of the source it covers; a section's similarity at the section level); a value outside 0 to 1 is refused on save and ignored when read | `search.nearby_min_score` | `0.65` |
| How similar two sections must be to count as copies of the same template text, 0.8 to 0.99 (section text starts with its document's title, so copies rarely reach 0.95); read on every indexing run | `search.nearby_template_similarity` | `0.90` |
| In how many other artifacts a section needs a copy (at `search.nearby_template_similarity` or more) to count as template text, which Nearby artifacts ignores; from 2 to 2000, read on every indexing run | `search.nearby_template_min_artifacts` | `10` |

To check the saved settings before the switch goes on, run `agnes admin search-models check`
(`GET /api/admin/search/check`, admin). The server calls the embeddings model, and the
re-ranking model when set, once with a fixed sample text, using the stored key. Each part
answers `ok`, `slow` (slower than its `timeout_ms`, so a search would skip it), `failed` with
the reason (host not allowlisted, no answer, a malformed answer, a vector length other than
`search.embeddings.dimensions`, a re-ranker that puts an unrelated text first) or `off`. A
failed call also prints a hint with the setting or step that fixes it (allowlist, key, wrong
route, unreachable server, wrong answer shape). The command exits 1 when the models are not ready. It also prints how many collection chunks still need a vector of the active model and, with the switch on, how many artifacts the indexer still has to work on (to embed, or to clear from the index once trashed; up to 1000), which shows the progress of a reindex after an upgrade or a model change; `--throughput` embeds eight full-size chunks through the active source (endpoint or built-in) and prints chunks per second and the hours the rest would take, which is the estimate to read before changing the model on an instance with a large collection.

The optional API key a server at a typed `url` (or the Keboola GPU preset)
receives as `Authorization: Bearer` is the vault row `search/api_key`, set with
`agnes admin search-key set` (or `PUT /api/admin/search/api-key`) and read on
every call. A server picked with `provider` receives only that provider's key,
set with `agnes admin ai-key set --provider <name>`; this works with
`llm_model_routing` off.

### SQL text size

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Largest SQL text accepted, in UTF-8 bytes | `query.max_sql_bytes` | `1048576` (1 MiB) | `src.sql_length.max_sql_bytes()` |
| Largest SQL text checked against access rules by parsing, in UTF-8 bytes | `query.max_inspected_sql_bytes` | `262144` (256 KiB) | `src.sql_length.max_inspected_sql_bytes()` |

The cap covers `POST /api/query` (and every caller of the same code: the MCP
`query` tool, artifact live data), `POST /api/query/hybrid` (the statement
and each `register_bq` sub-query), the `where` and `from_query` of
`POST /api/v2/scan` and `/api/v2/scan/estimate`, and an access-policy body.
Longer text is refused with `413 sql_too_long` before it is parsed; a policy
body over the cap fails validation with `sql_too_long`. The access check parses a statement with DuckDB, which costs time and memory
proportional to its length, so it has its own, lower cap:
`query.max_inspected_sql_bytes`; a statement over it (but within
`max_sql_bytes`) is refused `413 sql_too_long_to_inspect`. Read on every
request, so a change in `/admin/server-config` applies without a restart. A
non-positive or non-numeric value falls back to the default.

### Query answer limits

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Maximum rows returned by `POST /api/query` | `query.max_rows` | `1000000` | `app.api.query._max_query_rows()` |
| Approximate size of the rows one query answer carries, in bytes | `query.max_result_bytes` | `268435456` (256 MiB) | `src.result_rows.max_result_bytes()` |

`query.max_rows` clamps the request's `limit`. The same ceiling applies to
callers of the catalog runner, including artifact live data, workflows and
certified-query reference runs. It must be a positive integer. When the key is unset or invalid, existing deployments still use
`AGNES_MAX_QUERY_ROWS` with its original parsing, then the built-in default
if needed. An invalid value in `instance.yaml` logs a warning once per
process. Set `query.max_rows` in Server config or in `instance.yaml` to take
over live, then remove the legacy variable from the deployment configuration.
Server config offers the legacy fallback or the built-in default as the
reset value when the static file leaves this key unset.

The cap covers `POST /api/query` (and every caller of the same code: the MCP
`query` tool, `agnes query` on the server, artifact live data, certified
query checks) and `POST /api/query/hybrid`, on every engine: local DuckDB,
internal tables, BigQuery and Databricks. Rows are taken in batches sized
from the widest row so far and measured as they arrive, close to their JSON
size (text by its length, a number, date, time, UUID or decimal as a fixed
size, a list or struct by its text form); once the next row would pass the
cap, Agnes stops taking rows and the answer holds the rows that fit with
`truncated: true`, the same flag the row limit sets. The cap bounds the copies
Agnes builds (row list, response model, JSON body), not the engine's own
result: DuckDB holds a statement's whole result before the first row is
taken, and a BigQuery or Databricks result arrives whole. That is bounded by
the row limit and `query.timeout_s` (and the remote engines' own caps). A single
row larger than the cap gives an empty, truncated answer. The REST response
includes the limiting setting and its effective value, and the CLI and MCP
tool explain what to change. Both settings are read on every request, so a
change in `/admin/server-config` applies without a restart. A non-positive,
non-numeric or boolean byte cap falls back to the default.
`/api/v2/scan` has its own cap, `api.scan.max_result_bytes`.

### CLAUDE.local.md uploads

`upload.local_md_max_bytes` defaults to 1048576 (1 MiB), in UTF-8 bytes.
The server and the CLI read it for each upload run; it is editable in
`/admin/server-config` without a restart. Admin saves require a positive
integer, excluding booleans; `null` restores the default. Invalid manually
edited values use the default. `agnes push` skips oversized notes with a warning while
continuing other uploads. The server refuses oversized notes with
`422 local_md_too_large` before replacing the existing file. Global HTTP-body
admission and JSON-parsing limits are separate work.

The CLI bounds the original file before redacting tokens. When the health
probe cannot read the live limit, the CLI uses 1 MiB for that run and may
skip a file the server would accept; retry once the health probe recovers.
Dry-run reports the same size-based skip.

### Disk guard: `disk_guard`

The `disk_guard` section holds the settings of the disk guard, which holds a
table sync back while the data disk is below the disk floor. The rollout switch
`features.disk_guard` is off by default; with it on, the Keboola table sync and
the materialized sync read these values.
Every key is read on every call and editable in `/admin/server-config`
without a restart; an invalid stored value falls back to its default.

| Key | Default | Meaning |
|---|---|---|
| `disk_guard.floor_gib` | `2` | Free space in GiB the data disk should keep. A number above 0. |
| `disk_guard.floor_pct` | `10` | Free space as a percentage of the data disk it should keep. A number above 0, up to 100. |
| `disk_guard.transient_backoff_minutes` | `["5", "15", "60"]` | Minutes to wait before each successive retry. Whole numbers above 0. |
| `disk_guard.max_wait_minutes` | `60` | Longest any wait for disk lasts: a waiting table is checked again at least this often. A whole number above 0. |
| `disk_guard.alert_reminder_hours` | `24` | Hours between reminders to admins while a shortage lasts. A whole number above 0. |

### SQL execution time

`query.timeout_s` limits execution of queries sent to `POST /api/query`.
The default is 600 seconds. Admins change it in `/admin/server-config`;
each request reads the current value without a restart. Invalid or
non-positive values use the default. Interrupted DuckDB statements return
`400` with `Query error: query timed out`. A DuckDB statement whose client
disconnects is interrupted at once instead of running on to the limit, and
its audit row says `query cancelled because the client disconnected`; a
data-app query that enters the shared query cache's single flight is left
to finish, because other viewers may join it and wait for the same result. Internal queries use the same
limit; direct BigQuery and Databricks calls receive the remaining budget
and retain any shorter engine limit. BigQuery extension interruption is
best effort; its configured job timeout remains the backstop.

The execution timer starts after preparation. Catalog routing and BigQuery
dry runs are not cancellable by this timer. On Postgres, copying internal-table
rows has its own timer of the same length, separate from the statement's; it
ends the copy after the row in hand, but it cannot interrupt a Postgres read in
progress. The DuckDB-backend copy has no timer.

This does not cap the number of queries executing at once. Aggregate query
admission is a separate follow-up. Artifact live-data queries retain their
own deadline.


### Queries over built-in tables

On Postgres a statement over a built-in table (`agnes_audit`, `agnes_telemetry`
and the like) runs on a per-request DuckDB copy of the caller's rows. Each copy
gives DuckDB a limited amount of memory and spills the rest to disk, so the
number of copies alive at once is limited: without that, a few parallel reads of a large
table exceed the app container's memory limit and the kernel kills the process.

| Setting | Default | Meaning |
|---|---|---|
| `query.internal_max_concurrent` | `2` | Copies alive at once. Raise it only together with the app's memory limit. |
| `query.internal_memory_limit_mb` | `768` | DuckDB memory per copy. The limit covers DuckDB, not everything a request holds. |
| `query.internal_max_queued` | `8` | Statements that may wait for a free slot; one more is refused at once. |
| `query.internal_queue_timeout_s` | `60` | Seconds a statement waits before it is refused, never longer than `query.timeout_s`. |

A refused statement answers `429` with a `Retry-After` header and audit refusal
`internal_busy`. A dry run takes a slot only when it has to copy rows. Admins
change these in `/admin/server-config`; each request reads the current value
without a restart, and invalid or non-positive values use the default.

### Audit trail

See [`observability.md`](observability.md) for the full audit/activity-trail
inventory and which trails have a retention policy.

`audit_log` keeps its own knob and its own daily job (`audit-prune`). The
other trails below are pruned by the daily `retention-prune` sweep
(`POST /api/admin/run-retention-prune`) and all default to `0` — **keep
forever**, so the sweep deletes nothing until an operator opts a trail in.
Pruning a trail never touches the live state beside it: `sync_history` is
pruned while `sync_state` (what the manifest and `agnes pull` read) is not,
and `agent_scope_snapshots` is pruned while the `agents` rows are not.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Telemetry export statement bound (seconds, `0` = no bound; a read over it answers 504) | `telemetry.export_statement_timeout_s` | `300` | `get_usage_export_statement_timeout_ms()` |
| `audit_log` retention (days, `0` = keep forever) | `audit.retention_days` | `365` | `get_audit_retention_days()` |
| `sync_history` retention (days, `0` = keep forever) | `retention.sync_history_days` | `0` | `get_sync_history_retention_days()` |
| `llm_usage` retention (days, `0` = keep forever) | `retention.llm_usage_days` | `0` | `get_llm_usage_retention_days()` |
| `agent_scope_snapshots` retention (days, `0` = keep forever) | `retention.agent_scope_snapshots_days` | `0` | `get_agent_scope_snapshots_retention_days()` |
| `llm_calls` retention (days, `0` = keep forever) | `retention.llm_calls_days` | `0` | `get_llm_calls_retention_days()` |
| `chat_message_feedback` retention (days, `0` = keep forever) | `retention.chat_feedback_days` | `0` | `get_chat_feedback_retention_days()` |
| `usage_events` retention (days, `0` = keep forever) — `USAGE_EVENTS_RETENTION_DAYS` env var wins when set; pruned by its own `POST /api/admin/telemetry/prune` job, not the sweep (on the DuckDB app-state backend at most 50,000 rows per run) | `retention.usage_events_days` | `0` | `get_usage_events_retention_days()` |
| `artifact_visits` retention (days, `0` = keep forever), by close or, for a visit stranded open, last report | `retention.artifact_visits_days` | `365` | `get_artifact_visits_retention_days()` |
| Recently opened history retention (days, 1 to 3650; `0` or an invalid value in `instance.yaml` means the default 90, logged as a warning, and the admin write path refuses them with `422`), by last open; a person may choose shorter for their own history | `retention.artifact_recent_opens_days` | `90` | `get_artifact_recent_opens_retention_days()` |
| Finished workflow run detail retention (days, `0` = keep forever, at least 7), by `finished_at`; unset keeps service workflow runs 30 days and people's workflow runs forever (`docs/workflows.md` → Run history) | `retention.workflow_runs_days` | unset | `get_workflow_runs_retention_days()` |
| Time one bulk reassign of a person's artifacts may run before it reports the rest as not attempted (`docs/artifacts.md`) | `artifacts.handover.request_budget_s` | `20` | `_budget_s()` in `app/api/artifacts_handover.py`, every request |
| Hours before an artifact access end date its owner is reminded, once per date; `0` is off (`docs/artifacts.md` → Access end dates) | `artifacts.access_end_reminder_hours` | `72` | `artifacts_config()["access_end_reminder_hours"]` |
| Time and scroll measuring on public links (`docs/artifacts.md`) | `artifacts.engagement.idle_seconds`, `report_seconds`, `close_minutes`, `min_active_seconds`, `max_new_visits_per_hour` | `60`, `15`, `15`, `10`, `500` | `src.artifacts.engagement.settings()` |
| Admin > Activity > Artifacts: failed previews one retry call queues (1 to 5000) and seconds a computed overview section, and the artifact inventory of one window, is reused (0 to 3600, `0` computes every request) | `artifacts.admin_overview.retry_cap`, `cache_seconds` | `500`, `60` | `retry_cap()` and `cache_seconds()` in `app/services/artifacts_overview.py`, every call |
| Live cursors on artifact documents (`docs/artifacts.md` → *Live cursors*, switch `artifact_live_cursors`), each per app process: open sockets per person per room, per room, per process, and sockets still waiting for their ticket | `artifacts.live_cursors.max_sockets_per_user`, `max_sockets_per_room`, `max_sockets_per_process`, `max_unauthenticated_sockets` | `5`, `300`, `3000`, `200` | `app.artifacts.presence.limits()`, per connection |
| Finished background job retention (days, `0` = keep forever), by `finished_at`; applies only while the `jobs_retention` rollout switch is on. Only `done` and `failed` rows, deleted by the hourly `jobs-prune` job in batches of 5,000 for about 20 seconds a run, so a large backlog drains over several runs; agent runs and the SharePoint baseline kinds are kept (`docs/jobs-classification.md`) | `retention.jobs_days` | `30` | `get_jobs_retention_days()`, every run |
| Extraction run detail retention (days, `0` = keep everything), by `started_at`: the detail of a run older than the window (and of its shards) is deleted by the hourly `extraction-runs-prune` job, in batches of 1,000, deleting for about 20 seconds a run (on top of the time it takes to find the runs to keep), and replaced by one summary row per day, connection, status and phase in `extraction_run_days` (runs, files seen and done, tokens, estimated cost), which the fleet export `extraction_runs_daily` reads together with the detail, so its counts do not drop. Running runs are never deleted, and per connection the newest 20 top-level runs, the newest failed, the newest finished, the newest 10 done ones, the first run and the first finished one, and for every scope the newest run that covered it stay with their shards, because the source card, the folder reindex and the graph onboarding export read them. The run history of a connection lists only the retained runs, the extraction breakdown says how many runs were pruned on the UTC days of its period (their failures and skips are not counted), and the detail of a pruned run answers 404 `run_not_found` | `retention.extraction_runs_days` | `90` | `get_extraction_runs_retention_days()`, every run |
| `web_journey_samples` retention (days, `0` = keep forever) — defaults ON; also prunes the `web_events` browser activity table. `web_journey_samples` rows carry no content and no user id, `web_events` rows carry the user id and no content (#2951, TEAG-3463) | `retention.web_journeys_days` | `90` | `get_web_journey_retention_days()` |
| Daily state-backup retention (number of dated backups kept, the new one included, at least `1`; unlike the trails above `0` never means forever) — the nightly `agnes-db-backup.sh` job on a VM deployed with the Terraform module; covers the `system.duckdb` copy and the Postgres side-car `pg_dump`. See [`DEPLOYMENT.md`](DEPLOYMENT.md) → *Ops tooling* | `retention.daily_backups_days` | `8` | read by the host script on every run |
| When the nightly backup and its quick restore check run, as a systemd calendar expression — see [`DEPLOYMENT.md`](DEPLOYMENT.md) → *Ops tooling* | `backup.daily_schedule` | `*-*-* 03:17:00` | re-read by the host every 5 minutes |
| When and how often the newest Postgres dump is restored in full, as a systemd calendar expression | `backup.full_restore_schedule` | `Sun 19:00:00` | re-read by the host every 5 minutes |
| Tables, comma-separated, whose rows the daily quick check does not load; tables that reference one of them through a foreign key or are partitions of one, directly or through other tables, are skipped too (until a VM runs the current backup script, keep listing them, such as `corpus_chunk_vectors`) | `backup.quick_check_skip_table_data` | `corpus_chunks` | read by the host script on every run |
| Session transcript retention (days since last activity, `0` = keep forever) — uploaded Claude Code sessions and exported chat transcripts, each removed with the rows derived from it; see `docs/observability.md` | `retention.session_transcripts_days` | `0` | `get_session_transcripts_retention_days()` |

**Unsent form answer retention.** `artifacts.limits.draft_retention_days` (Server config, 1 to 365, default 30) is how many days a reader's unsent answers to an artifact form stay on the server after their last change; the daily `artifacts-reserved-expire` job deletes older ones. Read on every run.

**Form answer receipt retention.** `artifacts.limits.response_receipt_retention_days` (Server config, 1 to 3650, default 90; a value outside that range in `instance.yaml` is held to it) is how many days the receipt of a saved form answer stays. Within it a resent answer with the same ref is recognised and saved once, and the fields it carried count as sent; after it a resent ref creates a new answer and those fields count as unsent again. The daily `artifacts-reserved-expire` job deletes older receipts (Postgres only). Read on every run.

**Composed artifact limits.** `artifacts.limits.max_composed_part_bytes` (64 KiB to 100 MiB, default 5 MiB) caps one part of a composed artifact version (its design, behaviour, content or one dataset) and `artifacts.limits.max_composed_total_bytes` (1 MiB to 100 MiB, default 30 MiB) all its parts together; both are editable in Server config and read on every publish, and the compiled page is still held to `max_html_bytes`.

**Row check at publish.** `artifacts.limits.publish_row_check_s` (Server config, 1 to 20, default 20; optional, a missing, malformed or out-of-range value uses the default) is how long creating or publishing a `shared`-mode artifact may spend running its new or changed live-data queries once to check their row cap; each query gets the lower of `query_timeout_s` and the time left. A query over its cap refuses the publish with `422 row_cap_exceeded`; one the check cannot finish in time is published with a `row_check_unavailable` warning. The cap of 20 seconds leaves time for the write within the CLI's 30 second and MCP's 60 second request timeouts. Read on every publish.

**MCP tool fetch limits.** `artifacts.limits.max_fetch_pages`, `max_fetch_rows`, `max_fetch_bytes`, `max_fetch_run_bytes`, `max_fetch_calls_per_day` and `max_fetch_page_concurrency` (Server config, read on every run) bound the MCP tool fetches of an artifact's live data and, with the same values, the inputs of a certified query when it is certified and in its daily check; one run of either may take as long as `artifacts.limits.query_timeout_s`. The daily call budget is counted per artifact and per certified query (`certified_query:<id>`), each against `max_fetch_calls_per_day`. A certified query run stops with an `input_*` error instead of using an input that hit any of these limits. A person's or an agent's own run of a certified query (`POST /api/certified-queries/{id}/run`) uses the same limits for its inputs, counted against the same per-query budget.

**Certified query run rows.** `certified_queries.run_max_rows` (Server config, default `1000`, at least `1`, read on every run) is the most rows a run of a certified query returns, through `POST /api/certified-queries/{id}/run`, `agnes certified-query run` and the MCP tool `certified_query_run`; the rest is cut off and the answer carries `truncated: true`. The value is never more than the `POST /api/query` row ceiling, and its SQL runs within `query.timeout_s`. A value that is not a whole number of at least 1 is refused by the admin save with `422`; one already in `instance.yaml` falls back to the default with a warning. Certifying and the daily check keep their own limit of 1000 rows.

**Artifact size limit and a reverse proxy.** `artifacts.limits.max_html_bytes` (Server config, 1 MiB to 100 MiB, default 30 MiB) is read on every request. A request to `/api/artifacts*` or `/api/mcp*` carries serialized bytes, with JSON escaping and the envelope, so a reverse proxy in front of Agnes needs a request body limit above up to 6 x the value + 1 MiB (the bundled Caddyfile sets none). Agnes refuses a larger body with `413` before parsing it (a chunked body is read until a chunk takes it over the cap); that check bounds request body bytes, not process memory, and it reads the setting separately from the publish check, so a save in between can let one request see the old value at one step. A publish near the limit needs several times its size in memory while it is built, indexed and stored; the artifact code review sends a bounded excerpt to the model but scans the whole page, and an agent reading a page in 200,000-character chunks loads the whole page on every chunk (measured: about 1.5 GB peak server memory for a 29 MB page and 2.2 GB for a 50 MB page while one reader reads it to the end), so size memory for it before raising the limit. Asset uploads and working copies have their own caps.

### Conversation corpus export (push sink)

See [`observability.md`](observability.md) for the full shape (spec 3.12)
and the pull endpoint (`GET /api/admin/conversations/corpus`) this shares
its content-export policy gate with.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Push-sink config block (`None` = off) | `observability.conversation_export` | unset | `get_conversation_export_config()` |

Unset by default: the scheduler never enqueues the `conversation-export`
worker job. Setting `endpoint` turns it on; `headers_secret_env` names an
environment variable holding `OTEL_EXPORTER_OTLP_HEADERS`-shaped auth
headers (never the header value itself in `instance.yaml`);
`interval_minutes` (default `60`) sets the scheduler's cadence; `surfaces`
optionally narrows which chat surfaces are included (empty = every
surface). Same `observability.content_export` policy gate as the pull
endpoint — refuses with no outbound request at all, and never advances the
watermark, when that policy is off or excludes workload `chat`.

### Agent execution policy

Operator bounds on per-agent execution profiles (sandbox template, egress
hosts, max turns, tool timeout, per-run USD budget). An owner's
`PUT /api/v1/agents/{agent_id}/execution-profile` is refused `422` above a
ceiling or outside an allowlist. See [`agents.md`](agents.md).

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Allowed sandbox templates, egress host globs, and the `max_turns_ceiling` / `tool_timeout_s_ceiling` / `run_budget_usd_ceiling` / `max_run_minutes_ceiling` bounds | `agents.execution` | `{}` (no templates or extra egress allowed; ceilings 200 turns / 3600 s / 50 USD / 30 minutes) | `get_agent_execution_config()` |

### Computers

A persistent machine per owner, with Docker inside, that the owner's agents
work in. Behind the `computers` switch (`features.computers_enabled`). Every
key is read on each call, so an admin changes it without a restart, on
`/admin/server-config` (Server & operations → Computers) or in `instance.yaml`; reader:
`src.computers.config.settings()`.

| `instance.yaml` key | Default | Meaning |
|---|---|---|
| `computers.backend` | `incus` | Machine backend. |
| `computers.kind` | `auto` | `vm`, `container` or `auto` (a VM where the host allows it, else a system container). |
| `computers.image` | `agnes-computer/<app version>`, or the newest alias of the same release on the host | Image alias a machine is launched from; a container computer adds `/container` unless the alias ends with it. See [`computers.md`](computers.md#image). |
| `computers.cpus` | `2` | CPUs per machine. |
| `computers.memory_mb` | `4096` | Memory per machine, in MiB. |
| `computers.disk_gb` | `20` | Disk per machine, in GiB. |
| `computers.max_running` | `0` (no cap) | Host-safety cap on machines running at once on the instance, counted over everyone. A conversation whose computer cannot start because of it does not run, and the chat says why. |
| `computers.max_per_owner` | `1` | Computers one person may have, their agents' computers included. A person's agents share "My computer"; raise it to let people give an agent a computer of its own. Creating one beyond it answers `409 computer_limit_per_owner`; people already above it keep their computers. |
| `computers.pool_min_free_gb` | `5` | Free space, in GiB, the host's storage pool must keep; below it a computer of an agent's own is refused with `409 computer_no_room`. |
| `computers.idle_stop_minutes` | `60` | Minutes without activity before a running machine is stopped. |
| `computers.terminate_idle_days` | `0` | Days stopped before a machine is deleted; `0` never deletes. |
| `computers.runner_url` | `http://computers-runner:8791` | Address of the computers runner sidecar. |

### Render service

Headless-browser renders of artifact versions and URLs (`POST /api/render-jobs`,
MCP `artifact_render`, CLI `agnes render`), behind the
`artifact_content_and_design_separation` switch. Every key, `render.previews.*`
included, is read on each call and set without a restart on
`/admin/server-config` (Integrations → Artifacts), with
`agnes admin config apply` or in `instance.yaml`; reader:
`app.render.settings.settings()`. Renders run in the
apps-runner sidecar (compose profile `apps`), from the Agnes image itself,
which carries Chromium; URL renders follow `chat.docker_egress_mode` and
`chat.docker_egress_allow_hosts`. See
[`architecture.md` → Render service](architecture.md#render-service).

| `instance.yaml` key | Default | Meaning |
|---|---|---|
| `render.max_concurrent` | `2` | Renders running at once (1 to 16); the rest wait in the queue. |
| `render.max_queued` | `10` | Renders that may wait (1 to 200); one more answers `429 render_queue_full`. |
| `render.max_per_caller` | `2` | Renders one caller may have queued or running (`429 render_caller_busy`). |
| `render.timeout_seconds` | `60` | Hard limit for one render, browser start included (10 to 110). |
| `render.capture_reserve_seconds` | `10` | Seconds of that limit kept for each viewport still to capture while an artifact's live data loads (3 to 30). The wait for live data ends early enough to leave them; queries still running then report `timed_out`. |
| `render.retention_minutes` | `60` | How long results and screenshots stay readable to their caller. |
| `render.trace_max_elements` | `500` | Most bound numbers a render's trace lists per viewport (1 to 2000); the rest are counted and the trace is `truncated`. |
| `render.trace_max_bytes` | `262144` | Largest stored trace of one viewport, in bytes (16 384 to 1 048 576); numbers past it are left out and the trace is `truncated`. |
| `render.browser_memory_mb` | `1024` | Memory limit of one browser container, in MiB (256 to 8192). |
| `render.browser_cpus` | `1.0` | CPUs of one browser container (0.25 to 8). |
| `render.browser_pids` | `512` | Process limit of one browser container (64 to 4096). |
| `render.browser_tmp_mb` | `256` | In-memory temporary space of one browser container, in MiB (64 to 4096). |
| `render.previews.sizes` | `[720, 480, 240]` | Widths in pixels of the WebP copies of each artifact's stored cover that cards load (at most 4, each 64 to 1200; other values are ignored). Read by `src.artifacts.thumbs.sizes()` on every call, also while the render switch is off; covered by `artifact_static_previews`. See [`artifacts.md` → Cover images](artifacts.md#cover-images-and-link-previews). |

The preview service ([`architecture.md` → Preview service](architecture.md#preview-service))
photographs artifact versions without a picture of their own. It uses the
`render.browser_*` limits above and runs while the `artifact_static_previews`
switch is on; reader: `app.render.settings.preview_settings()`.

| `instance.yaml` key | Default | Meaning |
|---|---|---|
| `render.previews.enabled` | `true` | Off stops new screenshots at once and cancels waiting ones. |
| `render.previews.timeout_seconds` | `45` | Hard limit for one screenshot (10 to 110); past it the try is a problem. |
| `render.previews.recycle_after_renders` | `200` | Screenshots before the preview container is started fresh (1 to 10000). |
| `render.previews.recycle_after_minutes` | `60` | Minutes before the preview container is started fresh (1 to 1440). |
| `render.previews.backfill_per_hour` | `120` | Older artifacts queued per hour (0 to 3600, 0 stops it); new versions are not limited. |

### AI model routing

Behind the `llm_model_routing` switch ([`feature-flags.md`](feature-flags.md)).
Keys are read on every call and take effect on the next extractor built. See
[`llm-routing.md`](llm-routing.md#model-routing-llm_model_routing) for the
resolution order, the cascade, the fallback and the refusals.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Model for each tier: `light`, `standard`, `heavy` (aliases `haiku`, `sonnet`, `opus`) | `ai.tiers` | unset: each tier uses today's `MODEL_TIERS` | `connectors/llm/routing.py::resolve_tier()`, every call |
| Model or tier per workload, or per `workload/purpose` (the purpose key wins) | `ai.routes` | `{}` (no routes: calls use their feature's model setting or `ai.model`) | `connectors/llm/routing.py::resolve_route()`, when the extractor is built |
| Model or tier a failed structured answer is rerun on, per the same keys; needs a route under the same key and, while the switch is on, a priced model | `ai.cascades` | `{}` (no cascade) | `connectors/llm/routing.py::resolve_route()`, when the extractor is built |
| Tiers or models, comma-separated and tried in order, that a call moves to when its model is unreachable, rate-limited, out of quota or failing upstream, per the same keys; needs a route under the same key and, while the switch is on, priced models | `ai.fallbacks` | `{}` (no fallback: a failed call fails) | `connectors/llm/routing.py::resolve_route()`, when the extractor is built |
| Admin-set price per model id the built-in price table does not know: `input=<USD> output=<USD>`, optionally `cache_read=` and `cache_write=`, per million tokens | `ai.prices` | `{}` (an unknown model prices at the default price) | `src/llm_pricing.py::admin_prices()`, every priced call |
| Named AI providers next to the `ai:` one: per name, `provider`, the `models` it serves (empty is allowed only for an `openai_compat` provider, for example a server only `search.*.provider` uses) and its `base_url` or `vertex` settings; its key is the vault row `ai/providers/<name>/api_key` (`agnes admin ai-key set --provider <name>`, or the provider's card in `/admin/server-config`; a Vertex provider needs no key). An `openai_compat`, `openai` or `vertex` provider also takes `reasoning_effort` (`none`, `low`, `medium` or `high`), sent with the chat calls of a Copilot conversation on one of its models; see [`cloud-chat.md`](cloud-chat.md#llm-provider-a-named-providers-model-copilot-engine) | `ai.providers` | `{}` (every call on the `ai:` provider) | `connectors/llm/providers.py::serving_provider()`, when a routed extractor is built; `app/chat/copilot_providers.py::resolve()`, on every chat call to a named provider |

### Copilot model routing

Copilot is the default on Postgres app-state: an unset `chat.harness` resolves
to `copilot` there (`claude-code` on DuckDB), and `features.copilot_conversations`
with its independent `chat_durable_turns`, `agent_job_durable_runs` and
`agent_run_cancel` prerequisites is on by default. An explicit
`chat.harness: claude-code` keeps the Claude engine. This makes model routing, preparation and bounded background work available
without user model settings. Startup refuses missing prerequisites. Postgres
and sandbox contract 10 or newer are required.
An explicit agent model, current access, approvals and budgets still take
precedence. The foundation tool-delivery setting remains independent.

This is the only new rollout switch. Preparation, saved questions during
startup, automatic model choice and bounded background work share it; there is
no separate gateway executor or scheduled-result publication setting.

After deploying compatible application, worker, apps-runner and sandbox images,
an administrator can save the whole selection once in `/admin/server-config`.
The equivalent `POST /api/admin/server-config` payload is:

```json
{
  "sections": {
    "chat": {"enabled": true, "provider": "docker", "harness": "copilot"},
    "features": {
      "copilot_conversations": true,
      "chat_durable_turns": true,
      "agent_job_durable_runs": true,
      "agent_run_cancel": true
    }
  }
}
```

The save validates the merged effective configuration, Postgres backend,
independent prerequisites, model policies and existing sandbox-agent model pins
before writing anything. An incompatible selection returns a field-specific
`422`; it does not partially enable the engine. Existing deployment-owned pins
still take precedence and must agree with the intended selection.

Provider and harness selection require a restart. Use the save response's
`restart_targets` and the existing administration restart action; coordinate the
gateway and worker adoption. The running gateway retains its loaded selection
until restarted. This does not require recreating the VM. Model and effort
settings remain live and are read at each turn or provider attempt.

The rollout and three prerequisite switches remain independent live controls.
Turning one off refuses new Copilot inference and admission, settles
undispatched saved questions as `admission_disabled`, and retains history and
status/Stop receipts. Already dispatched requests require confirmed Stop to
prove termination. Valid background results wait without consuming delivery
attempts and resume after re-enabling; deleted or revoked destinations remain
permanent refusals. See [upgrade and rollback](migrations.md#copilot-upgrade-and-rollback)
before changing the application image.

Unpinned adaptive turns can request the light, standard or heavy tier with an
actually confirmed generation-3 Copilot runner. Eligible fresh private Web
conversations use fixed Haiku 5.5/low execution. They, and routed
conversations of the person who owns the agent, can delegate demanding work
to a separate background run on `chat.copilot.background_run_model` (or the
agent's pinned Claude model) at high effort. This does not use `ai.routes` or enable
`llm_model_routing`. See [the runtime contract](cloud-chat.md#keep-the-sandbox-image-fresh-docker-provider).

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Model of interactive conversations with no pinned model. A Claude model (the default) leaves the choice to the tiers below; a model an `openai_compat` or `openai` named provider lists, or a model that is not Claude from a `vertex` one, runs them all on that provider as one fixed model, while `llm_model_routing` is on. See [`cloud-chat.md`](cloud-chat.md#llm-provider-a-named-providers-model-copilot-engine) | `chat.copilot.conversation.model` | `claude-sonnet-5-5` | `current_model_policy()`, at every turn; `copilot_providers.default_model()`, on every model call |
| The same for agent API runs and delegated work | `chat.copilot.work.model` | `claude-opus-5-5` | `current_model_policy()`, at every turn; `copilot_providers.default_model()`, on every model call |
| Models a person may choose for a web conversation: Claude models the Copilot engine serves and models a named provider serves to chat. See [`cloud-chat.md`](cloud-chat.md#a-persons-model-choice-copilot-engine) | `chat.copilot.choice.models` | `[]` (no choice) | `copilot_choice.models()`, at every turn, on every model call and on `GET /api/chat/models` |
| Native tier requests and broker tier transitions per turn, integer 1–32 | `chat.copilot.routing.max_changes` | `8` | `current_routing_policy()`, every provider attempt; the bridge captures the turn limit at turn start |
| Light model and effort. A tier's model is a Claude model or, while `llm_model_routing` is on, a model a named provider serves to chat; the three tiers are all Claude models or all named providers' models that speak one wire, and a named provider's tier takes `none`, `low`, `medium` or `high` (unset: the provider's own). See [`cloud-chat.md`](cloud-chat.md#llm-provider-a-named-providers-model-copilot-engine) | `chat.copilot.routing.light` | `model: claude-haiku-5-5`, `reasoning_effort: low` | `current_routing_policy()`, every provider attempt |
| Standard model and effort | `chat.copilot.routing.standard` | `model: claude-sonnet-5-5`, `reasoning_effort: medium` | `current_routing_policy()`, every provider attempt |
| Heavy model and effort | `chat.copilot.routing.heavy` | `model: claude-opus-5-5`, `reasoning_effort: high` | `current_routing_policy()`, every provider attempt |
| Per-conversation background run observed-spend limit, finite positive USD | `chat.copilot.background_run_budget_usd` | `1.00` | `background_run_budget_usd()`, every admission and dispatch; smaller admitted, profile and conversation limits win |
| Background run model, one of the three supported Claude 5.5 model IDs, run at `high` effort | `chat.copilot.background_run_model` | `claude-opus-5-5` | `background_run_model()`, every admission; an agent's pinned Claude model wins and an admitted run keeps its model |
| Background run time limit, whole seconds from 60 to 3600 | `chat.copilot.background_run_time_limit_seconds` | `600` | `background_run_time_limit_seconds()`, every admission; the agent's stricter response timeout wins and an admitted run keeps its deadline |

Each tier accepts one of the three supported Claude 5.5 model IDs and
`low`, `medium`, `high` or `max` effort. Invalid settings are refused.
An accepted tier request is a hint; current agent authority, model pin,
pause and budgets still decide whether the next model call can run.

The background-run settings apply to eligible selected Copilot conversations,
both fixed and routed. An increase cannot enlarge an already admitted run. It limits observed token
spend; usage may arrive late, so it is not an invoice guarantee. Invalid or unavailable budget
configuration refuses admission or dispatch instead of removing the limit.

### Session analysis (conversation facet extraction)

See [`session-analysis.md`](session-analysis.md) for the full reference —
the two corpora, incremental caching, the reconciliation rules, and cost.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Facet-extraction config block (`None` = off) | `session_analysis.enabled` | `true` | `get_session_analysis_config()` |

On by default; `enabled: false` turns it off, for an instance with no model provider or a tight budget. `model` (blank = the
instance's own `ai.model`, which may be a frontier model — one call per
conversation, so pinning a small model here is the cost control) pins a
specific model; `corpora`
(empty = both) narrows to a subset of `[chat, analyst]`;
`max_conversations_per_run` (default `500`, clamped `1`-`10000`) and
`max_concurrent` (default `8`, clamped `1`-`32`) bound one scheduler tick.
Turning it on is what registers the scheduler rows for the enabled corpora,
at the scheduler's next reconcile and without a restart. `interval` sets their cadence as a
duration (`1 day`, `12h`, `1 week`; a bare number means minutes; default
hourly, clamped 5 minutes to 1 week), `interval_minutes` is the older spelling
it wins over, and `SCHEDULER_SESSION_FACETS_INTERVAL` (seconds) overrides both
for one deployment;
Postgres-only — a DuckDB-backed instance's drivers no-op cleanly rather than
erroring. The `conversation_language` facet additionally needs the optional
`agnes[session-analysis]` extra (just `langdetect` — pure Python, no torch).
The published image installs it. On a build that does not, that one field is
always `"und"` and every other facet is unaffected — the import is lazy and
its absence is a clean fallback, not an error.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Topic-clustering config block (`None` = off) | `session_analysis.clustering.enabled` | `true` | `get_session_analysis_clustering_config()` |
| Session sensitivity config (`None` = off; also off while `session_analysis` is off) | `session_analysis.sensitivity.enabled` | `false` | `get_session_sensitivity_config()` |
| Who rates sessions: `builtin` (the instance's model) or `http` (the organization's own provider, [contract](session-sensitivity-provider-contract.md)) | `session_analysis.sensitivity.provider` | `builtin` | `get_session_sensitivity_config()` |
| HTTP provider address; its host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`. Its bearer token is the vault row `session_analysis/sensitivity/provider_token` | `session_analysis.sensitivity.http.url` | — | `get_session_sensitivity_config()` |
| HTTP provider timeout per attempt, seconds (1 to 600); never longer than what is left before the rating run's call deadline, nine minutes into the run | `session_analysis.sensitivity.http.timeout_s` | `120` | `get_session_sensitivity_config()` |
| HTTP provider retries on 429, 5xx and network errors (0 to 10) | `session_analysis.sensitivity.http.retries` | `5` | `get_session_sensitivity_config()` |
| HTTP provider requests are gzip-compressed and sent with `Content-Encoding: gzip`; turn on only when the provider accepts it | `session_analysis.sensitivity.http.gzip` | `false` | `get_session_sensitivity_config()` |
| What a `yes` on a category does: `restrict`, `erase`, `record` (store only) or `off` (not required); merged over the shipped `personal: erase`, `pii_high: erase`, `mnpi: restrict`, `secrets: record`. A `yes` on a category with no action restricts. `secrets` is set by Agnes from its own secret scan and never required from a provider. The retired `categories.<name>.action` is read as a fallback | `session_analysis.sensitivity.actions.<category>` | see left | `get_session_sensitivity_config()` |
| Days an `erase` session is kept after it ended before its content is erased (1 to 3650; the retired `not_saved_hold_days` is read when unset; the sweep keeps running while rating is off if an erase is still waiting) | `session_analysis.sensitivity.erase_hold_days` | `7` | `get_session_sensitivity_hold_days()` |
| A session's participants (the person who ran an analyst session, a chat's participants) still read it in admin viewers, downloads and, except the conversation's creator who always reads it there, the agent API when it is restricted or erase-pending; off, only a super admin does | `session_analysis.sensitivity.owner_reads_restricted` | `true` | `get_session_sensitivity_config()` |
| Unrated characters that make a session due; also the built-in provider's chunk size (1000 to 200000) | `session_analysis.sensitivity.triggers.seal_chars` | `8000` | `get_session_sensitivity_config()` |
| Minutes after which a shorter unrated tail is rated (1 to 10080) | `session_analysis.sensitivity.triggers.tail_after_minutes` | `60` | `get_session_sensitivity_config()` |
| Minutes of quiet after which a session counts as ended (1 to 10080) | `session_analysis.sensitivity.triggers.quiet_minutes` | `30` | `get_session_sensitivity_config()` |
| Smallest unrated tail rated on the time trigger (0 to 200000) | `session_analysis.sensitivity.triggers.min_tail_chars` | `500` | `get_session_sensitivity_config()` |
| Failed ratings in a row before a session gets an error mark (1 to 1000) | `session_analysis.sensitivity.error_after_attempts` | `24` | `get_session_sensitivity_config()` |
| Provider calls a rating run makes at once: built-in chunk calls of all due sessions, or HTTP provider requests (1 to 64); the model's or provider's rate limits bound how many help | `session_analysis.sensitivity.concurrency` | `8` | `get_session_sensitivity_config()` |
| Stored ratings one rating run re-decides or scans for secrets after an action changes (0 to 100000000; 0 means no limit); the next run continues where it stopped, and retention does not erase a session that is not re-decided yet | `session_analysis.sensitivity.redecide.max_per_run` | `50000` | `get_session_sensitivity_config()` |
| Milliseconds the rating run pauses between pages of 200 stored ratings it re-decides after an action changes (0 to 60000) | `session_analysis.sensitivity.redecide.pause_ms` | `0` | `get_session_sensitivity_config()` |
| Built-in questions version; raise it after changing a question: raising the version re-asks pieces of sessions that are rated from now on; to re-rate stored sessions, run a backfill for their date range (1 to 1000000) | `session_analysis.sensitivity.builtin.questions_version` | `1` | `get_session_sensitivity_config()` |
| What scores the built-in provider's pieces: `llm` (one session-analysis model call per piece) or `decision_model` (one decision model call per piece, each category's question as a yes/no question, probability × 100 compared with the threshold, no LLM spend; set the thresholds for it after `python -m scripts.eval.sensitivity_agreement`) | `session_analysis.sensitivity.builtin.scorer` | `llm` | `get_session_sensitivity_config()` |
| Built-in provider per category (`mnpi`, `personal`, `pii_high` or a new one): `question`, `threshold` (0 to 100) and `aggregate` (`max`, or `share` of text in pieces scoring 50 or more) | `session_analysis.sensitivity.builtin.categories.<category>.question\|threshold\|aggregate` | `mnpi` 70 max, `personal` 30 share, `pii_high` 90 max | `get_session_sensitivity_config()` |

Nested under, and a separate gate from, `session_analysis.enabled` above,
and on by default whenever that is on; set it to `false` to keep facets
without topics. Also requires the `agnes[embeddings]` extra; on an image
without it every clustering read and job reports a clean "requires
`agnes[embeddings]`" reason rather than an error. `target_topic_size`
(default `20`, clamped `20`-`5000`, a floor that grows as the square root of
the corpus) and `max_topics` (default `500`, clamped `2`-`2000`) size `k`;
`min_topic_size` (default `5`, clamped `2`-`100`) collapses smaller clusters
into the reserved miscellaneous topic; `min_conversations` (default `100`,
clamped `10`-`100000`) is the floor below which a fit refuses rather than
emitting a degenerate result; `refit_interval_days` (default `7`, clamped
`1`-`365`) and `refit_drift_threshold` (default `0.20`, clamped
`0.01`-`1.0`) each independently trigger a refit, which starts from the
current topics; `cold_refit_interval_days` (default `30`, clamped
`1`-`3650`, editable in `/admin/server-config`) is how often a refit starts
from scratch instead; `random_seed` (default
`42`, clamped `0`-`2147483647`) is passed to `KMeans` for
reproducibility; `max_embed_per_run` (default `2000`, clamped `1`-`50000`)
bounds one assign tick's embedding work. See
[`session-analysis.md`](session-analysis.md#clustering-leaf-topics) for the
full reference.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Conversation taxonomy match policy | `session_analysis.taxonomy.match_threshold` | `0.95` | `get_session_analysis_taxonomy_policy()` |
| Conversation taxonomy naming policy | `session_analysis.taxonomy.max_naming_calls_per_run` | `200` | `get_session_analysis_taxonomy_config()` |

Matching runs whenever clustering runs and makes no LLM call. `match_threshold` (default
`0.95`, clamped `0.5`-`1.0`) is the lowest centroid cosine at which a new
cluster keeps an existing Conversation Topic; `retire_after_cold_refits`
(default `2`, clamped `1`-`100`) is how many consecutive cold refits a Topic
may go unmatched before it is retired. Both are editable in
`/admin/server-config` and read on every fit. See
[`session-analysis.md`](session-analysis.md#conversation-taxonomy-durable-topics)
for the full reference.

The naming pass, which does make LLM calls (one per new or drifted Conversation Topic, plus the
grouping calls of a first fit, recorded in `llm_calls` as `purpose="session_taxonomy"`), reads the
rest of the section on every run: `model` (blank
uses `session_analysis.model`, then the `ai:` block's model);
`rename_check_below` (default `0.92`, clamped `0.5`-`1.0`), the cosine below
which a named Conversation Topic is asked whether its name still fits;
`max_name_fit_checks_per_run` (default `5`, clamped `0`-`100`), `name_fit_below` (default `0.75`, clamped
`0.0`-`1.0`) and `name_fit_recheck_days` (default `14`, clamped `1`-`365`), which bound the check of names against
member labels and summaries;
`max_naming_calls_per_run` (default `200`, clamped `0`-`10000`);
`max_new_categories_per_run` (default `3`, clamped `0`-`100`) and
`max_new_themes_per_run` (default `1`, clamped `0`-`50`), which do not limit
the first grouping; `induction_max_topics` (default `400`, clamped
`20`-`5000`); and `naming_backfill_threshold` (default `0.10`, clamped
`0.0`-`1.0`), the share of analysed conversations still waiting for an
embedding above which naming waits. See
[`session-analysis.md`](session-analysis.md#naming-and-placement).

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Recurring-failure issue reports (`None` = off) | `session_analysis.enabled` | `true` | `get_session_analysis_failure_issues_config()` |
| Topic Findings (`None` = off) | `session_analysis.enabled` | `true` | `get_session_analysis_findings_config()` |
| Skill proposals from Topic Findings | `session_analysis.skill_proposals.enabled` | `false` | `switch_value("session_analysis_skill_proposals")` |
| Skill checks and apply | `session_analysis.skill_proposals.apply` | `false` | `switch_value("session_analysis_skill_apply")` |
| Agent findings (`None` = off) | `session_analysis.enabled`, thresholds under `session_analysis.findings.agent` | `true` | `get_agent_findings_config()` |

Also needs `session_analysis.enabled` and Postgres. `min_conversations`
(default `3`, clamped `1`-`10000`) and `min_users` (default `2`, clamped
`1`-`1000`) are the filing threshold within `window_days` (default `14`,
clamped `1`-`365`); `max_sessions_per_update` (default `25`, clamped
`1`-`200`) caps the conversations a report's admin panel lists, newest first. Read on
every run. See
[`session-analysis.md`](session-analysis.md#recurring-failures-become-issues).

Topic Findings also need `session_analysis.enabled`, clustering and
Postgres. Every key sits under `session_analysis.findings` and is read on
each run: `window_days` (default `30`, clamped `1`-`365`);
`low_success_gap_points` (default `15`, clamped `1`-`100`),
`low_success_min_conversations` (default `20`, clamped `1`-`100000`),
`low_success_min_users` (default `3`, clamped `1`-`10000`) and
`low_success_min_behavioral_share` (default `0.6`, clamped `0`-`1`);
`missing_knowledge_min_signals` (default `3`, clamped `1`-`100000`) and
`missing_knowledge_min_users` (default `2`, clamped `1`-`10000`);
`teaching_rate_multiple` (default `2.0`, clamped `1`-`100`) and
`teaching_min_users` (default `3`, clamped `1`-`10000`). See
[`session-analysis.md`](session-analysis.md#topic-findings).

Agent findings reuse
`window_days` and read their own keys under `session_analysis.findings.agent`, on each run:
`gap_points` (default `15`, clamped `1`-`100`), `min_conversations` (default `20`, clamped `1`-`100000`),
`min_users` (default `3`, clamped `3`-`10000`), `min_behavioral_share` (default `0.6`, clamped `0`-`1`),
`min_topics` (default `2`, clamped `2`-`1000`), `min_failures_per_topic` (default `2`, clamped `1`-`100000`)
and `max_person_share` (default `0.333`, clamped `0.05`-`0.333`). The floors on people, Topics and one person's
share are privacy floors: a setting can make them stricter, never looser. See
[`session-analysis.md`](session-analysis.md#agent-findings).

### Corporate memory

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Memory config block (`None` = off) | `corporate_memory_v2.enabled` | `true` | `get_memory_config()` |
| Model for the signal pass, improvement agent and check drafting | `corporate_memory_v2.model` | blank: `claude-haiku-5-5` on Anthropic/Vertex (falls back to the session analysis model when the provider lacks it); the session analysis model on `openai_compat` | `src/corporate_memory/llm_client.py::build_memory_extractor()`, every run |
| Model that writes Brain Pages and checks each sentence against its memory | `corporate_memory_v2.brain_pages_model` | blank: the `standard` tier model (`ai.tiers.standard`, Sonnet) | `src/corporate_memory/llm_client.py::build_brain_pages_extractor()`, every run |
| Who applies a proposal | `corporate_memory_v2.approval_policy` | `review` | `get_memory_config()` |
| Distinct users needed under `auto` | `corporate_memory_v2.min_distinct_users` | `2` | `get_memory_config()` |
| Share of conversations with a correction the fast path should catch (with the `brain_fast_path` switch) | `corporate_memory_v2.fast_path_catch_target` | `0.9` (clamped `0.5`-`0.99`) | `memory_fast_path_catch_target()`, every scored turn |
| What scores messages for the fast path: `embedding` (the classifier on the built-in embedding model) or `decision_model` (the decision model below, with the cutoffs shipped for its model name) | `features.brain_fast_path_scorer` | `embedding` | `fast_path.scorer()`, every scored turn |
| Decision model base address, a server with Kev's `/v1/systemone` API; its host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`. Its bearer token is the vault row `decision_model/token` (`agnes admin decision-model-key set`) | `decision_model.url` | — | `get_decision_model_config()`, every call |
| Decision model name the server serves, for example `kev-latest`; with `url` unset or empty, no decision model is configured | `decision_model.model` | — | `get_decision_model_config()`, every call |
| Decision model timeout per call, seconds (1 to 300) | `decision_model.timeout_s` | `30` | `get_decision_model_config()`, every call |
| Shortest evidence quote a re-read keeps | `corporate_memory_v2.keep_quoted_min_chars` | `20` (characters after collapsing spaces, clamped `1`-`500`) | `memory_keep_quoted_min_chars()`, every capture |
| Audience hints `auto` may apply (`org-wide`, `team`; `personal` and unknown values never) | `corporate_memory_v2.auto_audience_hints` | `[org-wide]` (empty or no known value = default; `POST /api/admin/server-config` refuses other values) | `get_memory_config()` |
| Groups that keep their own knowledge | `corporate_memory_v2.knowledge_groups` | `[]` | the improvement agent, at the start of each run |
| Under Brain autopilot, who company knowledge reaches: `groups` keeps an item with the group it was kept for (widening waits for a person); `everyone` proposes new and changed knowledge for everyone and lets Agnes widen a group's item, except sensitive domains, secrets and private conversations | `corporate_memory_v2.autopilot_reach` | `groups` | `src/corporate_memory/reach.py::reaches_everyone()`, every proposal and every autopilot decision |
| Memory Domains (id, slug or name) whose knowledge keeps its group reach under `autopilot_reach: everyone` | `corporate_memory_v2.sensitive_domains` | `[]` | `src/corporate_memory/reach.py::sensitive_domain_ids()`, every improvement run, autopilot decision and reach widening |
| Memory check budget, USD per UTC day | `corporate_memory_v2.check_daily_budget_usd` | `5.0` (clamped `0`-`1000`) | `get_memory_config()` |
| Runs per arm of a memory check | `corporate_memory_v2.check_runs_per_arm` | `3` (clamped `1`-`10`) | `get_memory_config()` |
| Pass-rate lift a proposal must show | `corporate_memory_v2.check_margin` | `0.5` (clamped `0.1`-`1.0`) | `get_memory_config()` |
| Memory-check attempts of one proposal run at once | `corporate_memory_v2.check_parallel_attempts` | `4` (clamped `1`-`16`) | `get_memory_config()`; the check runner's chat concurrency cap is raised to it |
| How often each memory item's checks are re-run (`0` = only when requested) | `corporate_memory_v2.recheck_interval_days` | `14` (clamped `0`-`365`) | `get_memory_config()` |
| Days without use or a passing re-check before an item is proposed for retirement (`0` = never) | `corporate_memory_v2.stale_after_days` | `90` (clamped `0`-`3650`) | `get_memory_config()` |
| Apply an upstream-approved note without a person | `corporate_memory_v2.trust_upstream_approval` | `false` | `get_memory_config()` |

On by default; it is a kill switch that stops the memory loop's spend. With `enabled: true` session analysis records what
users teach or correct, where the written-down description of the data is
wrong or silent, and what knowledge is missing, as memory signals, listed at
`GET /api/memory/signals`. Adds one LLM call per lesson found, not per
conversation. Needs `session_analysis` on as well. Postgres-only. Live —
read on every call via the `corporate_memory_v2` switch, so a save needs no
restart. While it is off, or on the DuckDB backend, no
corporate memory is delivered to anyone: the memory bundle and `agnes pull`'s
domain bundles are empty. See [`corporate-memory-v2.md`](corporate-memory-v2.md).
`check_daily_budget_usd: 0` runs no memory checks, and every proposal then
waits for a person.

The legacy `corporate_memory:` section (`distribution_mode`, `approval_mode`,
`auto_publish_min_confidence`, `review_period_months`, `notify_on_new_items`,
`extraction.model`, `domain_owners`, `domains` and the rest) was removed with
the legacy store in M7 part B (#3838). It is gone from `/admin/server-config`
and `config/instance.yaml.example`, and nothing reads it; the NER model for
anonymization is the top-level `extraction.model`.

Turning it on moves session analysis to the signals prompt version (currently
3), which asks for `knowledge_signals`, so both corpora (chat and analyst)
re-analyze their history once — that is how signals are captured from existing
conversations. A release that changes the signals prompt raises that version and
re-analyzes the history once more, on instances with the switch on only.
Turning it off again returns to version 1 and re-analyzes nothing: rows
already at a signals version count as current. An instance that never turns it on
keeps the version 1 prompt and pays for no re-analysis.

### Brain Score

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Points for a right answer by a trusted path | `brain_score.weights.trusted` | `1.0` (clamped `0`-`1`) | `get_brain_score_settings()` |
| Points for a right answer by a cited source | `brain_score.weights.sourced` | `0.75` (clamped `0`-`1`) | `get_brain_score_settings()` |
| Points for a right answer from nothing stored | `brain_score.weights.improvised` | `0.5` (clamped `0`-`1`) | `get_brain_score_settings()` |
| Points for a wrong answer | `brain_score.weights.wrong` | `0.0` (clamped `0`-`1`) | `get_brain_score_settings()` |
| Run budget, USD | `brain_score.default_budget_usd` | `15.0` (clamped `0`-`1000`) | `get_brain_score_settings()` |
| Brain Score answers at once, across questions and people | `brain_score.parallel_attempts` | `8` (clamped `1`-`25`) | `get_brain_score_settings()`; the scoring runner's chat concurrency cap is 25, the setting's ceiling. Each answer holds a sandbox, so the host's `docker_max_total_sandboxes`, its memory and the model provider's rate limits bound what helps |
| Time limit per question, seconds | `brain_score.attempt_timeout_s` | `600` (clamped `60`-`3600`) | `get_brain_score_settings()` |

The `brain_score` switch (`features.brain_score`, on by default) turns the
feature off for every route and command; stored sets are kept. A weight that
is not a number falls back to its default. All of it is read on every call, so
a save needs no restart.

### Voice calls to agents

People call an agent from its card on `/agents` or by dialling the agent's
phone number; Google Gemini Live speaks for the agent and Twilio carries phone
calls. User guide: `app/user_docs/voice-calls.md`. Postgres-only: on the
DuckDB app-state backend every voice and phone-number route answers
`501 requires_postgres_backend`. Every key is in the `voice` section of
`/admin/server-config` and is read when a call starts, so a save needs no
restart; a running call keeps the settings it started with.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| On/off (the `voice_calls` switch) | `voice.enabled` | `false` | `voice_config()` |
| Speech provider (only `gemini`) | `voice.provider` | `gemini` | `voice_config()` |
| Gemini Live model and API version | `voice.model`, `voice.api_version` | `gemini-3.1-flash-live-preview`, `v1beta` | `voice_config()` |
| Concurrent calls, whole instance / per agent | `voice.max_concurrent_calls`, `voice.agent_max_concurrent_calls` | `20`, `10` | `voice_config()` |
| Longest call (minutes; a spoken warning two minutes before) | `voice.max_call_minutes` | `20` | `voice_config()` |
| Minutes per agent per month / per person per day | `voice.agent_monthly_minutes`, `voice.user_daily_minutes` | `600`, `60` | `voice_config()` |
| Voice an agent speaks with unless its owner picks one | `voice.default_voice` | `Kore` | `voice_config()` |
| Speak a workflow call's opening lines (the phone line's own voice, before the agent connects) in the agent's voice when Twilio offers it as a Chirp 3 HD voice for the call's language (not Czech) | `voice.say_voice_follow_agent` | `false` | `twilio.chirp3_hd_voice()` |
| Tell the speech recogniser the call language (`inputAudioTranscription.languageCodes`); verified on `v1beta` (29 Oct 2026 dev call); a permanent setting, off by default; applies to every call, inbound and outbound | `voice.transcription_language_hint` | `false` | `gemini_live._input_transcription()` |
| Number Phone Enrolment calls come from (E.164, a number on the Twilio account) | `voice.enrolment_from_number` | empty (enrolment answers `503 voice_enrolment_not_configured`) | `voice_config()` |
| Switchboard number: callers type an agent's four-digit extension (E.164, a number on the Twilio account) | `voice.switchboard_number` | empty (no switchboard) | `switchboard_number()` |
| Seconds to wait for Gemini to accept a call | `voice.connect_timeout_s` | `5` | `voice_config()` |
| Seconds a stopping process lets running calls finish | `voice.drain_timeout_s` | `120` | `voice_config()` |
| Calls workflows may start in 24 hours, unanswered and uncertain ones included | `voice.outbound.max_calls_per_day` | `20` | `outbound_config()` |
| Telephony allowance (US dollars per minute) a workflow call reserves in the budget before it is placed | `voice.outbound.telephony_usd_per_minute` | `0.15` | `outbound_config()` |
| Latest chat messages and maximum characters given to the voice agent when a call starts from an open chat | `voice.context_turns`, `voice.context_max_chars` | `12`, `6000` | `conversation_context_limits()` |

A person has one call at a time. A call is admitted only with at least two
minutes left under every cap; otherwise the caller hears the line is busy.

**Secrets.** Three vault rows, never `instance.yaml` or an environment
variable: `voice/gemini_api_key`, `voice/twilio_account_sid`,
`voice/twilio_auth_token`. Set them with
`agnes admin voice-secret set gemini_api_key|twilio_account_sid|twilio_auth_token`
(the value comes from a hidden prompt), check them with
`agnes admin voice-secret status`, or use `PUT /api/admin/voice-secrets/{name}`.
They are read on every call, so a rotation applies to the next call. With
`voice.enabled` on and no Gemini key, the Call button is hidden and the API
answers `503 voice_not_configured`; without the Twilio pair, browser calls
work and phone calls and Phone Enrolment do not.

**Giving an agent a phone number.**

1. Buy a voice-capable number in the Twilio account whose SID and auth token
   are in the vault. Local numbers in some countries need a regulatory bundle
   approved by Twilio first.
2. In the number's voice configuration, set *A call comes in* to webhook
   `<public-url>/api/voice/twilio/incoming` (HTTP `POST`) and the *Call status
   changes* callback to `<public-url>/api/voice/twilio/status` (`POST`).
3. The agent's owner (or an admin) enters the number in E.164 form in the
   agent's **Voice calls** settings on `/agents`, or with
   `PUT /api/v1/agents/{agent_id}/voice-settings`. One number reaches one
   agent.
4. For Phone Enrolment, set `voice.enrolment_from_number` to a number on the
   same account (it may be one of the agents' numbers).

**The switchboard.** One number can reach every agent: the caller dials it and
types the agent's four-digit Agent Extension, which every agent gets the first
time calls are turned on for it and keeps for good.

1. Buy one more voice-capable number in the same Twilio account.
2. In its voice configuration set *A call comes in* to the **same** webhook as
   an agent's number, `<public-url>/api/voice/twilio/incoming` (`POST`), and
   the status callback to `<public-url>/api/voice/twilio/status` (`POST`).
   Agnes tells the switchboard apart from an agent's number by the number
   dialled; the Gather callbacks (`/api/voice/twilio/extension`,
   `/api/voice/twilio/pin`) are set by Agnes in its TwiML and need no console
   setting.
3. Set `voice.switchboard_number` to that number in E.164 form in
   `/admin/server-config`. Agent owners then see the extension, the dial
   string `<switchboard>,,<extension>` and an *Add to contacts* card in the
   agent's **Voice calls** settings.

Wrong codes are limited to three per call, ten per calling number per hour
and 200 per instance per hour. An agent's owner can also require the caller's
personal Phone PIN, which each person sets on their profile page; see
`app/user_docs/voice-calls.md`.

`<public-url>` must be exactly the origin Agnes believes is its own:
`AGNES_BASE_URL`, then `SERVER_URL` (see
[Public origin & data-rails URLs](#public-origin--data-rails-urls)), or, when
neither is set, the host the request arrived on. Twilio signs every request
over the full URL it called, and Agnes recomputes that signature over its
own public origin; a scheme, host or port that differs (an `http://` behind a
TLS proxy, an alternate hostname) fails the check and every call is refused
with `403`. The media stream is opened back to the same origin over `wss://`,
so the ingress must keep a WebSocket open for longer than
`voice.max_call_minutes`.

---

### iPhone push notifications

Push notifications to the Agnes iPhone app through Apple's push service: an
answer is ready, an approval or question card waits, and a silent retract once
that card is answered. User guide: `app/user_docs/push-notifications.md`;
design: [`architecture.md` → *iPhone push and human decisions*](architecture.md#iphone-push-and-human-decisions).
Postgres-only. Every key is in the `push` section of `/admin/server-config`; a
save needs no restart. The switch, the team ID, the key IDs and the signing keys
are read on every send. The topic, the device cap and the registration rate are
read when a phone registers: a phone keeps the topic it registered with, so a
changed `push.apns.topic` reaches a phone only once it registers again.
The team ID and the topic also form the app ID in
`/.well-known/apple-app-site-association` on the artifacts host, independent of
the switch; without a valid team ID that host answers 404 there.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| On/off (the `push_notifications` switch) | `push.apns.enabled` | `false` | `apns_enabled()` |
| Apple team ID that owns the key | `push.apns.team_id` | empty (nothing is sent) | `apns_config()` |
| Bundle ID of the app build (the APNs topic) | `push.apns.topic` | `com.keboola.agnes.ios` | `apns_config()` |
| Key ID for production (Release builds: TestFlight, App Store) and sandbox (Debug builds) | `push.apns.production_key_id`, `push.apns.sandbox_key_id` | empty (a phone of that environment is refused with `503 push_not_enabled`; the other environment is unaffected) | `apns_config()` |
| Phones one person can have registered | `push.max_devices_per_user` | `10` | `max_devices_per_user()` |
| Device registrations per person per hour | `push.registrations_per_hour` | `30` | `registrations_per_hour()` |
| Age in minutes after which an Inbox notification is no longer pushed (it stays in the Inbox); read on every drain | `push.inbox_max_age_minutes` | `30` | `inbox_max_age_minutes()` |
| Inbox notifications pushed one by one to one phone within a minute; the rest arrive as one summary | `push.inbox_burst_limit` | `5` | `inbox_burst_limit()` |

The `.p8` signing key of each environment is a vault row,
`push/apns/production/signing_key` and `push/apns/sandbox/signing_key`, set
through the write-only `/api/admin/push-secrets/{environment}`
(`agnes admin push-secret set production --value-stdin < /path/to/apns-key.p8`).
The two environments are independent: either one key enabled for Sandbox &
Production, with the same key ID in both settings and the same file in both
vault rows, or a separate key per environment, which is Apple's default for a
new key. A key serves every instance that pushes to the same app; each instance
stores its own copy. The resolvers live in
`src/push/config.py`.

---

### Session telemetry required by group

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Groups whose members must send their Claude Code and Codex sessions | `session_telemetry.required_for_groups` | absent (nobody) | `src.session_telemetry.policy.required_group_names()` |

A list of group names, matched case-insensitively against the caller's groups
(directory-synced or made on the Access page). For a member, `GET /api/me`
reports `telemetry.required: true`, `agnes onboard` turns session telemetry on
with a personal token, and `agnes update` turns it back on at every session
start when it was switched off. Read on every call, so a save in
`/admin/server-config` applies without a restart. See
[`session-telemetry-managed-machines.md`](session-telemetry-managed-machines.md)
→ *People without a managed machine*.

### Claude Enterprise organization ids: `session_telemetry.enterprise_organization_ids`

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Claude organization ids that count as the company's Claude Enterprise organization | `session_telemetry.enterprise_organization_ids` | absent (no session is labelled `enterprise_org` or `other_account`) | `src.session_telemetry.account.enterprise_organization_ids()` |

A list of organization ids, compared case-insensitively with the
`organization.id` a Claude Code session's telemetry carries. The label is
decided when the session is projected, so a save applies without a restart to
every session projected afterwards; sessions already projected keep theirs until
the client-session reprojection runs again. The id is the organization's UUID,
which an owner of the Claude Enterprise organization finds in Claude under
**Settings › Account › Organization ID** (or **Organization settings ›
Organization**); Claude Code reports the same UUID as `organization.id`.

### Telemetry inbox limit: `session_telemetry.inbox_limit_mib`

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Telemetry inbox limit, in MiB | `session_telemetry.inbox_limit_mib` | `512` (valid 64 to 32768) | `src.session_telemetry.inbox.inbox_limit_bytes()` |

While the batches waiting in the telemetry inbox add up to more than the limit,
the store-first receiver answers `503` with `Retry-After: 1`. An unset value, a
value outside the range or one that is not a whole number means 512. The
receiver refreshes it together with its pending-total read (at most every two
seconds), so a save in `/admin/server-config` applies without a restart.

### Identity claims read limits: `session_telemetry.claims_statement_timeout_s`, `session_telemetry.claims_read_timeout_s`

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Limit per database statement of one claims read, in seconds | `session_telemetry.claims_statement_timeout_s` | `10` (valid 1 to 25) | `app.api.admin_telemetry_ingest.claims_timeout_s()` |
| Limit for all statements of one claims read together, in seconds | `session_telemetry.claims_read_timeout_s` | `20` (valid 1 to 25) | `app.api.admin_telemetry_ingest.claims_timeout_s()` |

`GET /api/admin/telemetry/identities/{identity_id}/claims` (`agnes admin
telemetry claims`, MCP `admin_telemetry_identity_claims`) reads the identity's
latest stored telemetry batches newest first, first today's partition (and any
later one), then one earlier day at a time, and stops once it has the requested
number. Batches are found through the identity's latest 100 sessions; each
found batch is then decoded for every session of the identity it carries. The
limits apply to the identity and batch queries: each query gets at most the
first limit, or what is left of the second, shared by all of them, whichever is
smaller, and the wait for a free connection slot is bounded the same way; a
query or wait cut off this way makes the request answer
`503 identity_claims_timeout`. Neither the pool's own connection checkout nor the
audit write after a successful read is covered. An unset value, a value outside the
range or one that is not a whole number means the default. The maximum is 25 s because
the CLI and the MCP tool give up after 30 s. Read on every call, so a save in
`/admin/server-config` applies without a restart.

The read relies on the GIN index `ix_telemetry_batches_session_refs`. Migration
0369 skips building it when the heaps of the `telemetry_batches` day partitions
add up to more than 1 GiB (TOAST and indexes not counted) and logs the
`CREATE INDEX` statement to run once off-peak. Without the index every day read
is a sequential scan of that day's partition, which on a busy instance can run
into these limits: build the index rather than raising the limits. Check with
`select indexrelid::regclass, indisvalid from pg_index where indrelid =
'telemetry_batches'::regclass`.

The build statement, `create index if not exists
ix_telemetry_batches_session_refs on telemetry_batches using gin (session_refs)
where session_refs is not null` (the one migration 0369 logs when it skips the
build), indexes every partition in one go and blocks telemetry inserts while it
runs, so run it in a maintenance window. If the index is listed but not valid,
rebuild it in a maintenance window in one transaction: `begin; drop index
ix_telemetry_batches_session_refs; create index
ix_telemetry_batches_session_refs on telemetry_batches using gin (session_refs)
where session_refs is not null; commit;` (a failure rolls both back). Until it ends, both reads and writes of `telemetry_batches` wait, so
the window has to allow for both. Building it while telemetry keeps arriving is possible with
PostgreSQL's per-partition procedure
(https://www.postgresql.org/docs/current/ddl-partitioning.html#DDL-PARTITIONING-DECLARATIVE-MAINTENANCE),
but it needs care with lock waits and with the day partitions ingest creates
and retention drops while it runs.

---

### Super admin mode: `access.super_admins` and `access.super_admin_enabled`

| Knob | `instance.yaml` path | Default | Read by |
|------|----------------------|---------|---------|
| Super admins: the emails that are super admins | `access.super_admins` (a list of emails, compared lowercased) | absent (nobody) | `app.auth.super_admin.listed_super_admin_emails()` |
| The `super_admin` rollout switch | `access.super_admin_enabled` | `false` | `app.auth.super_admin.super_admin_status()` |

Both are **operator-owned**. No environment variable overrides them and no API
writes them: the `access` section is not an editable server-config section, so
`POST /api/admin/server-config` and `agnes admin config apply` refuse it
(`422 switch_locked`), and the switch is listed as locked in the feature
switches of Instance settings and in the registry, `app/switches.py`. An
admin can therefore neither turn super admin mode on after preparing the role
nor turn it off. Edit the file on
disk: on a fleet VM that is `/data/state/instance.yaml`, the file on the data
disk that a VM replacement keeps (the static config folder on the boot disk is
wiped by a replace). A save from Instance settings rewrites that file and keeps
the `access` section, but drops YAML comments.

```yaml
access:
  super_admins:
    - root@example.com
  super_admin_enabled: true
```

Both are read on every call, so a change applies without a restart: removing an
email revokes that person's role at once, and a listed email that has no account
yet confers nothing until the person signs in as themselves.

The mode applies only when all three hold; otherwise every check behaves as with
the switch off and the app logs one error per reason:

- `access.super_admin_enabled` is true;
- at least one email is listed in `access.super_admins`;
- the instance runs on the Postgres app-state backend.

`GET /api/health` reports the result in `super_admin`: `off` (switch off),
`on`, `misconfigured` (switch on, nobody listed) or `unsupported_backend`
(switch on, DuckDB app-state). Check it after editing the file. What the mode
changes, who can do what and the checklist to follow before enabling it are in
[`RBAC.md`](RBAC.md#super-admin-mode); the switch row is in
[`feature-flags.md`](feature-flags.md).

### Collaborative Sessions guard rails

In a Collaborative Session (switch `channel_shared_context`, see
[`feature-flags.md`](feature-flags.md)) every use of a member's lent harness
is decided against that member's guard rails before it runs: allow, refuse,
or ask the member. The decision is made by the instance's own configured
model through `connectors/llm`; no other decision service is called. The key
below is in the AI group of `/admin/server-config` and is read on every call,
so a save applies to the next use without a restart. User guide:
`app/user_docs/collaborative-sessions.md`.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| The model the decision function calls on the instance's provider: a tier (`haiku`, `sonnet`, `opus`) or a model id; unset means the instance's configured model | `chat_channels.guard_rail_classifier_model` | unset | `src.chat_channels.config.guard_rail_classifier_model()` |

Fixed rules run first: a lent harness only reads, and a call that would
change something, or a tool named for deleting, granting, sending or
administering, is refused before the model is asked. When the model is not
configured, errors, times out (10 seconds) or gives an answer that cannot be
read, the use is refused with `403 guard_rail_classifier_unavailable` and a
`reason`: `llm_not_configured`, `llm_failed` or `unparseable`. With no model
configured, nothing lent can be used by other members;
`GET /api/v1/me/harness-options` reports it as `decision_function_ready: false`
and the lending form says so.

`python scripts/dev/guard_rail_eval.py`, run in the app container, sends a
fixed set of cases through the decision function and reports its answers, so
a model can be checked before members rely on it. It calls the configured
model, so it costs model tokens.

### Service account tokens

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| Days a service account's token lasts when it is minted without an expiry, 1 to 365 | `service_accounts.default_token_ttl_days` | `90` | `src.service_accounts.default_token_ttl_days()` |
| Days before a service account's token expires when every admin gets one Needs you item about it, 1 to 90 | `service_accounts.expiry_warning_days` | `14` | `src.service_accounts.expiry_warning_days()` |

Both apply only while the `service_accounts_v2` switch is on (with it off, a
token minted without an expiry lasts 90 days and nothing is warned of).
People's own tokens are not affected, and no token lasts longer than 365
days. Both are read on every call (the lifetime at every mint, the warning
window by the daily `service-account-token-expiry` job), editable in
`/admin/server-config` under Sign-in & access, with no environment
override. See [`RBAC.md`](RBAC.md#token-scopes).

### Admin changes from a chat: `chat_admin_policy` and `chat_admin_trust`

Both sections apply to admin changes from an admin's own chat. They are
read on every call and editable in `/admin/server-config` under Chat, with no
environment override and no restart. A chat can never write them, nor
`chat.broker_admin_reads`, `data_apps.allow_same_origin` or
`auth.allowed_domain`: the server-config and configure routes refuse a patch
that touches one of them when it comes from a chat credential.

| Knob | `instance.yaml` path | Default | Resolver |
|------|----------------------|---------|----------|
| What a chat does for one category of admin change: `allow`, `ask` or `deny` | `chat_admin_policy.<category>` | `allow` for `data_apps`, `tables`, `jobs_routine`, `knowledge`, `semantic`; `ask` for the other nine | `src.chat_admin_policy.policy_for()` |
| Whether a chat's reads from untrusted sources are recorded and hold its admin changes (the trust lists below apply only while this is on) | `chat_admin_trust.enabled` | `false` | `app.chat.outside_observer.outside_content_checks_on()` (switch `chat_admin_outside_content`) |
| MCP sources whose results a chat may read without the conversation becoming untrusted | `chat_admin_trust.trusted_connectors` | `[]` | `app.instance_config.chat_admin_trust()` |
| MCP sources that read mail | `chat_admin_trust.mail_connectors` | `[]` | same |
| Sender domains whose mail is trusted | `chat_admin_trust.trusted_email_domains` | the sign-in domains (`auth.allowed_domain`) | same |
| Web address prefixes whose pages are trusted | `chat_admin_trust.trusted_web_prefixes` | `[]` | same |

The categories are `data_apps`, `tables`, `jobs_routine`, `knowledge`,
`semantic`, `other_peoples_content`, `ownership_transfers`, `authority_graph`,
`accounts`, `secrets_and_sign_in`, `instance_config`, `audit_trail`,
`deletes_and_purges` and `other_admin`. An invalid policy value falls back to
the category's default. Admin changes from a chat are unavailable while
`data_apps.allow_same_origin` is on. List values are lower-cased.

## Annotated `instance.yaml` examples

The main configuration file lives at `config/instance.yaml`. See
`config/instance.yaml.example` for the full annotated template.

### Instance branding

```yaml
instance:
  name: "Acme Analytics"     # UI title, email subjects (get_instance_name)
  subtitle: "Acme Corp"          # Header subtitle (get_instance_subtitle)
  copyright: "Acme Corp"         # Footer credit, "Deployed by …" (get_instance_copyright)
  brand: "Acme Analyst"          # Product brand string (get_instance_brand)
  brand_short: "Acme"            # Short brand for body copy (get_instance_brand_short)
  favicon: "img/my-icon.png"     # Favicon href — static path, data: URI, or absolute URL (get_instance_favicon)
  theme: "blue"                  # UI palette (get_instance_theme); default is "paper" since Wave 0 (2026-08); "blue" opts out explicitly
  # ui_layout is retired (Wave 0, 2026-08) — rail is the only chrome; a configured value is ignored
  nav_style: "topbar"            # Nav-chrome variant (get_nav_style); default "rail"; independent of ui_layout above
  home_route: "/home"            # Landing after auth (get_home_route)
```

### Authentication

```yaml
auth:
  allowed_domain: "acme.com"     # Email domain restriction for login
```

Only emails from this domain can self-provision a new account via Google
OAuth or email magic link (when offered — see `auth.providers` in
`config/instance.yaml.example`); an already-existing account can still sign
in through either door regardless of domain. For a first-time magic-link
request, an address matching `allowed_domain` gets an account created on
the spot (mirroring what Google/Microsoft OAuth already do) and a real
link sent; an address outside the domain — or on an instance that leaves
`allowed_domain` unset — gets the same generic "check your email" response
but no account and no mail, exactly as before. While a group prefix gates
sign-in (`AGNES_GOOGLE_GROUP_PREFIX`, or `AGNES_MICROSOFT_GROUP_PREFIX` with
Entra group sync on), the magic link creates no new accounts either: the
link cannot check group membership. Google OAuth is optional —
if not configured, only password sign-in is available by default; the
email magic link is opt-in only (`auth.providers: [..., email]`). Opening the
emailed link shows a page and the person confirms with **Sign In**, so a mail
scanner that opens the link does not use it up.

### Email

```yaml
email:
  from_address: "noreply@acme.com"   # the only key read from YAML
```

The value must be one e-mail address: no display name, spaces or line breaks, ASCII only, at most
254 characters (64 before the `@`), with a host name after the `@` made of letters, digits and hyphens. Settings refuses anything else on save, and a stored value that does not pass is
not used: mail goes out as `noreply@example.com` and the server log says so.

Used for magic link authentication. The relay itself is env-only —
`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS`; there
are no `email.smtp_*` YAML keys (the send path reads the environment
directly). Without SMTP configured, magic links are shown directly in the
browser (development mode). Compatible with any SMTP relay (Gmail, Mailgun,
SendGrid SMTP, etc.).

SMTP is the **only** mail transport. Providers with an HTTP API are used
through their SMTP relay — e.g. for SendGrid set `SMTP_HOST=smtp.sendgrid.net`
with your API key as `SMTP_PASSWORD` (user `apikey`). The former SendGrid SDK
integration (`SENDGRID_API_KEY`) was removed: the SDK was never installed, so
that path only ever failed, and the key no longer counts as a configured mail
transport. The sender address comes from `SMTP_FROM` (the legacy
`EMAIL_FROM_ADDRESS` is still honored as a fallback).

### Server

```yaml
server:
  public_url: "https://data.acme.com"   # absolute base URL for request-less surfaces
  hostname: "data.acme.com"             # only the Telegram bot reads this (static file, at import)
```

`server.host` was dropped: nothing read it.

### Document source catalog

`document_sources.available_types` lists the reader-scoped document connectors an administrator can configure in Data sources when the instance uses PostgreSQL app state. The supported values are `sharepoint_documents`, `google_drive_documents`, `confluence`, and `domino`. The default is an empty list. Saving a connection defines its Collection and upstream scope. Each reader needs a delegated provider credential for that scope. SharePoint with reader access uses an eligible folder from an existing SharePoint connection and a dedicated destination Collection. The separate `google_drive` service account connection uses Collection grants and has its own setup.

`document_sources.reviewed_manifests` maps up to 500 document source connection IDs to SHA-256 digests of reviewed evidence manifests. The default `{}` approves no manifests. Copy the connection ID from the `source` parameter in the Data sources detail URL. Compute the SHA-256 digest of the manifest's exact file bytes, then stage the file at `${DATA_DIR}/document-evidence/<digest>.json`. In Instance settings → Data sources → Advanced, save the complete map using 64 lowercase hexadecimal characters for each digest. Agnes checks the staged file and source scope for each new or changed approval. After saving, choose **Refresh access** for each reader under **Reader access** on the connection detail.

The writable map replaces the static map as a whole. Remove an entry to revoke its approval. Clearing or resetting this setting saves `{}` and revokes every approval. Changes apply live. See [Reviewed Evidence Manifest](document-sources.md#reviewed-evidence-manifest) for the file format and refresh procedure.

### Data Source

```yaml
data_source:
  type: "keboola"               # keboola, bigquery, local (get_data_source_type)
```

### Users, groups, datasets and catalog

There are no `users`, `groups`, `datasets` or `catalog` sections. Accounts and
group membership live in the database (`users`, `user_groups`,
`user_group_members` — see [`RBAC.md`](RBAC.md)), and the table catalog is
`table_registry` (`/admin/tables`). The YAML keys were removed once nothing
read them any more.

---

## .env infrastructure variables

These are deployment secrets and infrastructure paths — distinct from the
per-instance knobs above. Copy `config/.env.template` to `.env` and fill in
values. Never commit `.env`.

### Required

| Variable | Description |
|----------|-------------|
| `JWT_SECRET_KEY` | FastAPI JWT token secret (generate with `secrets.token_hex(32)`) |
| `SESSION_SECRET` | Session cookie secret (generate with `secrets.token_hex(32)`) |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |

### Data Source (Keboola)

| Variable | Description |
|----------|-------------|
| `KEBOOLA_STORAGE_TOKEN` | Keboola Storage API token |
| `KEBOOLA_STACK_URL` | Keboola stack URL |
| `DATA_DIR` | Data directory path (default: `/data` in Docker, `./data` locally) |

### Data Source (BigQuery)

| Variable | Description |
|----------|-------------|
| `BIGQUERY_PROJECT` | GCP project for job execution/billing |
| `BIGQUERY_LOCATION` | BigQuery location (e.g., `US`, `us-central1`) |

### Optional

| Variable | Description |
|----------|-------------|
| `MICROSOFT_TENANT_ID` | Microsoft Entra ID directory (tenant) ID — a GUID or a verified domain. Multi-tenant endpoints (`common` / `organizations` / `consumers`) are refused; see [`auth-microsoft-oauth.md`](auth-microsoft-oauth.md) |
| `MICROSOFT_CLIENT_ID` | Microsoft Entra ID application (client) ID |
| `MICROSOFT_CLIENT_SECRET` | Microsoft Entra ID client secret value. All three are required for Microsoft sign-in and are read at process start |
| `SMTP_HOST` | SMTP relay host for magic link / password-reset / invite emails. The only mail transport — for SendGrid use `smtp.sendgrid.net` |
| `SMTP_PORT` | SMTP port (587 for STARTTLS, 465 for SSL) |
| `SMTP_USER` | SMTP username |
| `SMTP_PASSWORD` | SMTP password |
| `SMTP_FROM` | Sender address for outgoing auth mail (default `noreply@example.com`). Legacy `EMAIL_FROM_ADDRESS` is honored as a fallback |
| `TELEGRAM_BOT_TOKEN` | For Telegram notifications |
| `ANTHROPIC_API_KEY` | For `agnes admin ask` (LLM text-to-SQL on telemetry). Without this, it shows a clear 503 error. Not needed when the instance runs LLM calls through Vertex (`ai.provider: vertex` / `chat.llm.provider: vertex`). |
| `LLM_API_KEY` | API key for LLM proxy (LiteLLM, OpenRouter, etc.) |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to a GCP service-account JSON — one way to provide Application Default Credentials for the Vertex LLM provider (the others: gcloud user ADC, or a GCE/GKE attached service account) |
| `ANTHROPIC_VERTEX_PROJECT_ID` | GCP project hosting Claude on Vertex AI — env fallback for `ai.vertex.project_id` (server-side utility calls, and chat with `chat.llm.provider: main`). Chat otherwise uses `chat.llm.vertex.project_id` in `instance.yaml` |
| `CLOUD_ML_REGION` | Vertex AI region (`global`, `us-east5`, `europe-west1`, …) — env fallback for `ai.vertex.region`; defaults to `global` |
| `JIRA_DOMAIN` | Legacy fallback for `jira.domain` in `instance.yaml` (read only while that is empty) |
| `JIRA_EMAIL` | Legacy fallback for `jira.email` |
| `JIRA_WEBHOOK_SECRET` | Legacy fallback for the `jira/webhook_secret` vault secret (`agnes admin jira-secret set webhook_secret`) |
| `JIRA_API_TOKEN` | Legacy fallback for the `jira/api_token` vault secret (`agnes admin jira-secret set api_token`) |
| `JIRA_REFRESH_FIELDS` | Legacy fallback for `jira.refresh_fields` |
| `JIRA_ORG_DETAIL_FIELDS` | Legacy fallback for `jira.org_detail_fields` |
| `JIRA_PROJECT` | Legacy fallback for `jira.project` |
| `JIRA_PARQUET_DIR` | Legacy override of where the SLA poll and the consistency check read and write Jira parquets; unset, they use the served `${DATA_DIR}/extracts/jira/data` |
| `JIRA_CLOUD_ID` | Legacy fallback for `jira.cloud_id` |
| `DESKTOP_JWT_SECRET` | HS256 secret the notifications WebSocket (`/api/notifications/ws`) validates client tokens against. Unset = every connection fails auth (fail-closed). No in-repo flow mints these tokens yet — see issue #412. |
| `CONFIG_DIR` | Override config directory path |
| `AGNES_BUILDER_STUB` | `1` makes the conversational builders (Library items, agents, data packages, MCP sources, linked apps) answer with a scripted stand-in instead of calling the model — for UI work with no credential configured. Every turn reports which engine answered it and the page shows a standing notice, so a stubbed builder never passes for a real one. `TESTING=1` forces it (a test must not reach the network); otherwise it is opt-in, and deliberately NOT implied by `LOCAL_DEV_MODE` — that would leave no way to run a local instance with auth AND a real turn |
| `LOG_LEVEL` | Logging level: `debug`, `info`, `warning`, `error` |
| `DOMAIN` | Public hostname for Caddy TLS (production profile) |
| `DOMAIN_ALIAS` | Legacy hostname to keep answering during a domain migration (see [`docs/DEPLOYMENT.md`](DEPLOYMENT.md) → *Migrating to a new domain*). Read by both Caddy (the alias site block: notice page + 308 catch-all + a proxied MCP surface and session telemetry endpoint `/api/otlp/*`) and the app, which makes the MCP protected-resource metadata and 401 challenge alias-aware for this one hostname — `resource` follows it, the issuer stays canonical. Exactly one hostname, no list (Caddyfile env substitution is token-level). Blank or unset retires it. |
| `AGNES_BASE_URL` | Operator-pinned public origin (see below). Wins over `SERVER_URL`. |
| `SERVER_URL` | Deployment's public URL (see below). |
| `AGNES_INTERNAL_URL` | Data-rails-only server URL for the chat sandbox + workspace seed (see below). Wins over `SERVER_URL` when `chat.provider` is `docker`. |

### Public origin & data-rails URLs

Three URL variables with distinct jobs:

- **`AGNES_BASE_URL`**, then **`SERVER_URL`** — the *public origin* pin
  (`app/auth/public_url.py`). First non-empty wins; feeds MCP OAuth issuer +
  discovery metadata, connector/Cowork bundles, and external links. When both
  are unset, the origin is derived per-request from the incoming host
  (proxy-aware), so most TLS-proxied deployments don't need either.
- the *data rails* chain (`sandbox_rails_url()` in `app/chat/config.py`,
  exposed as `agnes_server_url()` in `app/chat/manager.py`): the URL the
  cloud-chat sandbox (`AGNES_SERVER` for the agnes CLI) and the seeded analyst
  workspace use to reach the server. Falls back to loopback for local dev. The
  order is **`AGNES_INTERNAL_URL`**, then **`SERVER_URL`**. The
    sandbox is a container on this host whose only network (under the default
    `chat.docker_egress_mode: none`) is an `internal` bridge with no route off
    the host and no external DNS, so the container-reachable address wins and
    a domain instance does not have to give up its public origin to fix chat.

> **Plain-HTTP deployments** (`tls_mode=none`, no TLS proxy): an `http://`
> non-localhost URL cannot serve as an MCP OAuth issuer (RFC 8414 requires
> HTTPS), so setting `SERVER_URL`/`AGNES_BASE_URL` to one disables the
> streamable MCP connector at `/api/mcp/http` — the app boots and logs a loud
> ERROR, everything else keeps working. To get cloud-chat data rails without
> touching the public origin (and without the ERROR), set `AGNES_INTERNAL_URL`
> instead — it feeds *only* the rails chain, never OAuth metadata. On
> `chat.provider: docker` you do not even need to unset `SERVER_URL`:
> `AGNES_INTERNAL_URL` takes precedence there.

---

## Related docs

- [`planning/configuration-surface-map.md`](planning/configuration-surface-map.md) —
  the map around this reference: every configuration layer, how a value is
  decided, where env vars and secrets come from, and where layers disagree.
- [`initial-workspace-override.md`](initial-workspace-override.md) — analyst
  workspace payload + init prompt (the IWT tier).
- [`seed-repo-contract.md`](seed-repo-contract.md) — seed-repo layout +
  install-prompt placeholders.
- [`auth-mcp-edge-identity.md`](auth-mcp-edge-identity.md) — trusting an
  identity assertion from an identity-aware edge proxy on the MCP endpoint.
- [`STORE_GUARDRAILS.md`](STORE_GUARDRAILS.md) — flea-market guardrail pipeline.
- `infra/modules/customer-instance/variables.tf` — Terraform knobs the upstream
  module exposes (incl. `home_route`).


### Edge identity for the streamable MCP endpoint: `mcp_edge_identity`

When the `mcp_edge_identity` switch is on (see [`feature-flags.md`](feature-flags.md)), `/api/mcp/http` trusts a signed identity assertion from an identity-aware edge proxy and runs the call as the matching active account. The section below sits in `/admin/server-config` and is read on every request, so a save applies without a restart. Setup, request flow and security model: [`auth-mcp-edge-identity.md`](auth-mcp-edge-identity.md).

| Knob | `instance.yaml` path | Default | Resolver |
|---|---|---|---|
| Assertion header | `mcp_edge_identity.header` | `Cf-Access-Jwt-Assertion` | `app.auth.mcp_edge_identity.load` |
| Request id header | `mcp_edge_identity.request_id_header` | `Cf-Ray` | same |
| Client IP header | `mcp_edge_identity.client_ip_header` | `Cf-Connecting-Ip` | same |
| Signing keys URL | `mcp_edge_identity.jwks_url` | empty (feature inert) | same |
| Issuer | `mcp_edge_identity.issuer` | empty (feature inert) | same |
| Audience | `mcp_edge_identity.audience` | empty (feature inert) | same |
| Allowed email domains | `mcp_edge_identity.allowed_email_domains` | none (feature inert) | same |
| Tool allowlist | `mcp_edge_identity.tool_allowlist` | none (every tool the account may use) | same |

### Chat message length

`chat.max_message_chars` is a positive integer with a default of `100000`. The shared sender gate and agent request validators read it on every call. It is editable in `/admin/server-config` and applies without restarting any process. Invalid or non-positive values fall back to the default. This is a character limit, not a byte limit. Large documents should use file uploads.
