# Configuration surface map

**Status:** current state, measured against `main` at `e58050e15` on 2026-09-21;
"Locked fields" (§2), "Write serialization" (§5) and findings F6, F18–F20
re-measured against `5cbc18487` on 2026-09-25.
**Drawing:** [`configuration-surface-map.html`](configuration-surface-map.html).
**What to do about it:** [single-source configuration proposal](../superpowers/specs/2026-09-21-single-source-config-design.md).
**Until that lands:** every new value or secret follows the interim rule in
[`CLAUDE.md` → "New configuration values and secrets"](../../CLAUDE.md#new-configuration-values-and-secrets--runtime-resolved-no-restart).

[`docs/CONFIGURATION.md`](../CONFIGURATION.md) is the per-knob operator
reference. This document is the map around it: which configuration layers
exist, how a value is decided, who writes each layer, where environment
variables and secrets come from — including the fleet repository that
provisions instances — and where two layers disagree today.

Citations name files and functions rather than line numbers; line numbers in
these files moved by hundreds of lines within a week.

---

## At a glance

| | Count | Method |
|---|---|---|
| Configuration layers | 7 | see §1 |
| Environment variable names read | ~440 | 291 literal in production code + 77 only in tests + ~70 read indirectly |
| …documented in `config/.env.template` | 88 | 240 of 291 production names are not (82%) |
| `instance.yaml` top-level sections | 49 | documented in `config/instance.yaml.example`; 21 live, the rest commented |
| …editable from `/admin/server-config` | 24 | `_EDITABLE_SECTIONS` in `app/api/admin.py` |
| Feature switches with a declared env var | 40 | `SWITCHES` in `app/switches.py` |
| Terraform variables | 66 | 51 in `customer-instance`, 15 in `cloud-pg` |
| DB tables that carry configuration | ~35 | see §7 |
| Precedence levels | 5 | see §2, with 4 exceptions |
| Lock mechanisms (a UI write is refused because something else decides the value) | 4, covering 9 distinct leaves (`support.intake_url` by two) | see §2 → Locked fields |
| Write paths into configuration | 5 | `.env`, Secret Manager, first-boot seed, admin overlay, `/api/admin/configure` |

---

## 1. The seven layers

| Layer | What lives there | Written by | Takes effect |
|---|---|---|---|
| **Environment variables** | ~440 names (§4) | startup script, compose, Dockerfile, vault sweep, chat manager (§3) | process start; vault-applied ones also on a coordination event |
| **`instance.yaml` static base** | `config/instance.yaml`, 49 documented sections — absent on a Terraform-provisioned VM (F2) | the deployment (read-only mount) | restart |
| **`instance.yaml` admin overlay** | `${STATE_DIR}/instance.yaml`, 24 editable sections + `database.*` | `/admin/server-config`, `/api/admin/configure`, `agnes admin config`, Terraform first-boot seed, hand edit | within seconds for most sections; some need a restart (§5) |
| **Terraform** | `infra/modules/customer-instance` (51 vars), `infra/modules/cloud-pg` (15) | operator or fleet | apply, then boot |
| **Runtime / DB stores** | ~35 tables: table registry, connections, RBAC, agents, marketplaces, templates, vault | admin UI, API, CLI, scheduler, connectors | live |
| **Analyst workspace** | `~/.config/agnes/`, `<workspace>/.claude/` | `agnes init`, `agnes update` | next CLI run |
| **Fleet repo** (`keboola/agnes-fleet`) | GitHub Actions secrets, `instances/*.tfvars`, `infra/instance/fleet.tfvars` | a human via pull request; workflows; Terraform | apply, then boot |

A separate, eighth tier — the **Initial Workspace Template** — supplies the
analyst workspace payload and the `/home` init prompt, resolved as operator IWT
clone > bundled snapshot. In override mode it takes ownership of `CLAUDE.md`,
skills and the non-Agnes keys of the workspace `settings.json`.

---

## 2. How a value is decided

Most knobs resolve **first non-empty wins**:

1. **Environment variable** — read by the resolver at call time.
2. **Deployment pin** — `AGNES_CONFIG_ENDPOINT_LOCKS`, applied by
   `_apply_config_endpoint_locks` *after* the merge, so it beats the overlay.
   A write to a pinned field answers 409 `field_locked_by_deployment`. Five
   credential-endpoint leaves only — see *Locked fields* below.
3. **Admin overlay** — `${STATE_DIR}/instance.yaml`, deep-merged over the base
   per leaf by `_deep_merge` (dicts recurse, everything else is replaced).
4. **Static base** — `config/instance.yaml`, loaded by `config/loader.py`.
5. **Built-in default** — in the resolver in `app/instance_config.py`.

There is **no generic `AGNES_<SECTION>_<KEY>` mapping.** A key is
env-overridable only if someone wrote the pair: the 40 `Switch` entries in
`app/switches.py` declare `config_keys` ↔ `env_var` explicitly (resolved by
`switch_value`), and about 35 more resolvers hand-roll
`os.environ.get(...) or get_value(...)`. The switch naming is conventional but
hand-written and breaks where history demanded it (`features.news_enabled` →
`AGNES_NEWS_ENABLED`, `kai.broker_mcp_enabled` → `KAI_BROKER_MCP_ENABLED`).

**Four exceptions to the rule:**

| Key | Actual order | Why |
|---|---|---|
| `data_source.type` | overlay > `DATA_SOURCE` env > default | deliberate inversion in `get_data_source_type`, so a stale `.env` cannot shadow a UI edit |
| `database.backend` | outside the chain | read straight from the overlay by `src/db_state_machine.py`, memoized for the process lifetime, owned by the backend state machine |
| `jira.*` and vault `jira/*` | overlay > static base > `JIRA_*` env; vault > `JIRA_API_TOKEN` / `JIRA_WEBHOOK_SECRET` | interim, TEAG-227: the connector moved to `instance.yaml` + vault (`connectors/jira/config.py`, read per call) and keeps the old variables only as a fallback until every instance has moved its values; a follow-up removes the env read. `JIRA_DATA_DIR` / `JIRA_PARQUET_DIR` stay env-only deployment paths |
| `chat.*` | overlay only | `app/main.py` boots `load_chat_config(<state>/instance.yaml)` — the static base is never read for the section, with one exception: `chat.concurrency_per_user`, which `concurrency_cap` resolves from the merged config on every session create |

**Footgun (documented in `CONFIGURATION.md`):** a knob pinned in `.env` can
never be changed through `/admin/server-config`, because the UI writes the tier
the env var shadows. The editor says so for nine leaves; for everything else the
save is accepted and does nothing (below).

### Locked fields

A field is *locked* when something other than the admin overlay decides its
value and the editor knows it. There is no single lock mechanism; there are
four, each written for one case:

| Mechanism | Leaves | Read side | Write side | "Is it set" |
|---|---|---|---|---|
| **Deployment pin** — `AGNES_CONFIG_ENDPOINT_LOCKS`, parsed by `get_config_endpoint_locks` (`src/orchestrator_security.py`) | 5, a closed set (`_LOCKABLE_ENDPOINT_PATHS`): `auth.keboola.{stack_url,oauth_host}`, `data_source.keboola.stack_url`, `data_source.databricks.host`, `support.intake_url` | `_apply_config_endpoint_locks` writes the pin into the merged config, so every reader sees it; `KeboolaClient`, `KeboolaStorageClient` and `DatabricksStatementClient` refuse any other host in their constructors (`assert_endpoint_pin_allows`) | 409 from `POST /server-config` (`_validate_endpoint_locks_in_patch`) and `/configure`; `src/connection_specs.py` refuses to store an off-pin `source_connections` row | entry present, well-formed, on the closed list |
| **Section env lock, `extraction`** — `_EXTRACTION_ENV_LOCKS` (`app/api/admin.py`) | 1: `facts.cache_user_turn` ← `AGNES_EXTRACTION_FACTS_CACHE_USER_TURN` | the resolver's env > overlay order; the facts pass also refuses a per-connection override (`connectors/sharepoint/facts_extraction.py`) | 409 (`_validate_extraction_section`) | set, blank included |
| **Section env lock, `support`** — `_SUPPORT_ENV_LOCKS` = `support_config.SETTING_ENV_NAMES` | 3: `intake_url`, `cutover_at`, `retry_interval` ← `AGNES_SUPPORT_*` | resolver env > overlay | 409 (`_validate_support_section`) | set and non-blank (`support_config.env_override`) |
| **Endpoint-local** — `_SUMMARIES_ENV` (`app/api/artifacts_admin.py`) | 1: `artifacts.summaries.llm_enabled` ← `AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED` | resolver env > overlay | 409 from `PUT /api/admin/artifacts/summaries`, with a smaller body (no `section`/`field`/`env_var`) and its own `locked_by_env` field on GET | set, blank included |

The first three share one contract with the panel: `_known_fields_resolved`
marks each leaf `env_var` + `env_locked: true` per request, the panel renders it
read-only with a *locked* badge, and a save touching it answers 409 — even when
the value equals the pinned one, because `collectSection` posts every rendered
leaf. The endpoint and support passes also replace the rendered value with the
one in force; the `extraction` pass does not (`_apply_extraction_env_overrides`
is an empty body), so a locked `cache_user_turn` shows the overlay value. The
Terraform module assembles the pin in `main.tf`: `pin_keboola_endpoints` turns
`keboola_stack_url` into the three Keboola entries and `config_endpoint_locks`
appends free-form ones, which is how two entries for one path arise (F6).

**Every other env-decided value is unlocked.** The 39 editable switches declare
their env var in the registry, yet no pass reads it: a set `AGNES_*_ENABLED`
leaves the section field editable, the save answers 200, lands in the overlay
and changes nothing. Verified on `5cbc18487`: with `AGNES_NEWS_ENABLED=0`,
`POST /api/admin/server-config` `{"features": {"news_enabled": true}}` returns
200, `switch_value("news")` stays `False`, and `features.news_enabled` carries
no `env_locked`. The *Feature flags* table does label the source `env`, but the
form above it stays writable. The ~35 hand-rolled `os.environ.get(...) or
get_value(...)` pairs are in the same position (finding F18).

Not to be confused with `Switch.editable=False` + `lock_reason`, a
*structural* lock: the key is not offered at all (`effect="deploy"`, a security
lock, or an unmet dependency), whatever the environment holds.
`_PARTIALLY_EDITABLE_LOCKED_SECTIONS` keeps such a switch locked while one other
leaf of its section is editable (`artifacts.code_review.model`).

**`${VAR}` references** resolve anywhere in the static base
(`config/loader.py`; unset → empty string plus a warning). In the overlay they
resolve only in a credential-shaped leaf, outside the `connectors` section, and
only for an env var bound to that exact field (`app/config_env_refs.py`). The
default bindings are `ai.api_key` → `ANTHROPIC_API_KEY` / `LLM_API_KEY` /
`OPENROUTER_API_KEY`, `ai.anthropic_api_key` → `ANTHROPIC_API_KEY`, and
`auth.keboola.client_secret` → `KEBOOLA_OAUTH_CLIENT_SECRET`;
`AGNES_CONFIG_OVERLAY_ENV_REFS` replaces them.

**Cross-process propagation:** a sibling process notices an overlay save
within seconds by the file's `(mtime_ns, size)` fingerprint
(`_overlay_fingerprint`), without a restart.

---

## 3. Where environment variables come from

| Producer | Typical names | Character |
|---|---|---|
| **Terraform startup script** (`startup-script.sh.tpl`) | `JWT_SECRET_KEY`, `SESSION_SECRET`, `POSTGRES_PASSWORD`, `COMPOSE_FILE`, `AGNES_APP_CPUS` | the real production birthplace: one heredoc writes ~72 names to `/opt/agnes/.env` (0600) on every boot |
| **GCP Secret Manager** (fetched by the script) | `KEBOOLA_STORAGE_TOKEN`, OAuth client, `runtime_secret_env` entries | fetched at boot, then written as `.env` lines |
| **Self-minted on the VM** | `SCHEDULER_API_TOKEN`, `AGNES_VAULT_KEY`, `DISPATCHER_PG_PASSWORD`, `APPS_RUNNER_TOKEN` | generated on first boot, read back later; in neither Terraform nor Secret Manager |
| **Host-derived** | `AGNES_PG_SHARED_BUFFERS`, `AGNES_PG_WORK_MEM`, `*_MEM_LIMIT` | computed from `/proc/meminfo`; consumed by Docker and Postgres, not by Agnes |
| **`config/.env.template` → operator** | 88 names | the human-facing contract for self-hosted installs |
| **`docker-compose.yml`** | `DATA_DIR=/data`, `AGNES_ROLE`, `AGNES_WORKER_LANES`, `API_URL`, 15× `KAI_SANDBOX_*` | container shape; `apps-runner` and `kai-gateway` deliberately have no `env_file` |
| **Dockerfile** | `AGNES_VERSION`, `RELEASE_CHANNEL`, `AGNES_BUILD_TAG`, `AGNES_BUILD_ID` | the only category baked into the image; `env_file` overrides `AGNES_TAG`, so only `AGNES_BUILD_TAG` survives as build identity |
| **Vault / `.env_overlay`** | `ANTHROPIC_API_KEY`, marketplace PATs, IWT PAT | written by the admin UI, applied to `os.environ` at boot (`app/main.py`) and on a coordination event |
| **Chat manager → sandbox** | `AGNES_SERVER`, `AGNES_SESSION_ID`, `AGNES_DAILY_BUDGET_USD` | built from `instance.yaml` values at spawn time |

Two of these producers appear in no configuration file: the vault sweep writes
`os.environ` from a database row, and the chat manager builds the sandbox
environment from config. For those variables the authoritative value is data,
not a file. GitHub Actions (~30 CI-only names) and `tests/` (77 test-only
names) never reach production.

---

## 4. Environment variable taxonomy

| Category | Count | Prefix | Examples |
|---|---|---|---|
| Secrets / credentials | ~40 | mostly bare | `ANTHROPIC_API_KEY`, `KEBOOLA_STORAGE_TOKEN`, `JWT_SECRET_KEY`, `AGNES_VAULT_KEY` |
| Paths / layout | ~29 | mixed | `DATA_DIR`, `CONFIG_DIR`, `STATE_DIR`, `AGNES_TEMP_DIR` |
| Feature toggles | 40 + ~9 ad hoc | `AGNES_*` | `AGNES_STUDIO_ENABLED`, `AGNES_CHAT_ENABLED`, `AGNES_SKIP_CACHE_WARMUP` |
| Tuning: time | ~37 | `AGNES_*`, `KAI_*`, `SCHEDULER_*` | `AGNES_QUERY_TIMEOUT`, `SCHEDULER_TICK_SECONDS` |
| Tuning: size / concurrency | ~25 | `AGNES_*` | `AGNES_MAX_QUERY_ROWS`, `AGNES_PG_POOL_SIZE`, `UVICORN_WORKERS` |
| Branding / white-label | 12 | `AGNES_INSTANCE_*` | `_BRAND`, `_THEME`, `_LOGO_SVG`, `_FAVICON` |
| Process shape | ~10 | `AGNES_*` | `AGNES_ROLE`, `AGNES_WORKER_LANES`, `AGNES_COORDINATION_BACKEND` |
| Build stamp | 6 | `AGNES_*` | `AGNES_VERSION`, `AGNES_BUILD_ID` |
| Sandbox-injected | ~20 | `AGNES_*` | `AGNES_SERVER`, `AGNES_TOKEN`, `AGNES_SESSION_ID` |
| Test-only | 77 | `AGNES_TEST_*`, `AGNES_E2E*` | `AGNES_E2E_DOCKER`, `KBC_TEST_*` |
| CI-only | ~30 | `GHCR_*`, `AR_*` | never read by Python |

**Naming.** 197 of 368 literal names (54%) carry `AGNES_`. There is no enforced
rule, but one seam holds: a name is bare when it is someone else's contract
(`ANTHROPIC_API_KEY`, `DATABASE_URL`, `UVICORN_WORKERS`) and `AGNES_` when
Agnes invented it. The drift is where Agnes invented a name and did not prefix
it — `DATA_DIR`, `STATE_DIR`, `SERVER_URL`, `DOMAIN`, `LOCAL_DEV_MODE`,
`SEED_ADMIN_EMAIL`, the whole `SCHEDULER_*` family — and in half-finished
renames where both halves are still read: `DATA_DIR` ↔ `AGNES_DATA_DIR`,
`DATABASE_URL` ↔ `AGNES_DB_URL`. `KAI_*` vs `AGNES_CHAT_*` is a second
unresolved split for one subsystem.

**Documentation drift.** 240 of the 291 names read in production code are not
in `config/.env.template` (82%); `CONFIGURATION.md` covers about 110, so even
together they document under half. 37 template names are never read by
literal name — most legitimately indirect, a few only by `scripts/ops/` shell.
**The switch registry is the only zero-drift surface:** it declares env name,
YAML path, type, default, editability and restart effect in one place, and the
admin panel and docs derive from it.

---

## 5. `instance.yaml`

2 465 lines in `config/instance.yaml.example`, about 90% commented
documentation. Largest sections: `extraction` (~67 keys), `corporate_memory`
(~54).

| Group | Sections | Editable |
|---|---|---|
| Identity & look | `instance`, `theme`, `library`, `store`, `digests` | 3 of 5 |
| Process topology | `deployment`, `database`, `coordination`, `redis`, `analytics`, `ducklake` | 0 of 6 |
| Auth & access | `auth`, `access`, `security`, `access_policies` | 2 of 4 |
| Data | `data_source`, `remote_query`, `materialize`, `profiler`, `distribution`, `connectors` | 4 of 6 |
| AI & chat | `ai`, `chat`, `sessions`, `session_analysis`, `agent_profiles` | 3 of 5 |
| Knowledge | `corporate_memory`, `collections`, `facts`, `knowledge`, `extraction`, `sharepoint`, `acl_sync` | 6 of 7 |
| Operations | `observability`, `audit`, `retention`, `backups`, `notifications`, `issues`, `support` | 0 of 7 |
| Other | `features`, `guardrails`, `mcp`, `api`, `studio`, `data_apps`, `email`, `telegram`, `server`, `marketplace`, `initial_workspace` | 6 of 11 |

`marketplace`, `access_policies`, `agent_profiles` and `kai` are writable
through the admin API but absent from the example file.

**Fails at startup:** an unreadable overlay (`InstanceConfigUnreadable`), an
inconsistent multi-process topology (`DeploymentConfigError` in
`app/startup_guards.py`), a typo in `analytics.backend`, `switch_value()` on a
runtime-view switch.

**Fails open:** an unparseable overlay at first load (F17).

**Warns only, and keeps going:** missing or unsupported `config_version`;
missing `instance.name` / `auth.allowed_domain`; an unset `${VAR}` (→ empty
string); **any failure loading the static base** — the instance then serves
built-in defaults for every section the overlay does not cover (finding F2).
Booleans are permissive: only `0/false/no/off/""` are false, so a typo is true.

**Validated only on the write path** (`POST /api/admin/server-config`):
unknown section → 400; `auth`/`server` without `confirm_danger` → 400;
a changed non-empty `instance.logo_svg`/`logo_mark_svg`/`support`/`overview`/`custom_scripts`
without `confirm_danger` → 400; a changed `instance.privacy_policy_url` that is not http(s) or
relative, `instance.workspace_dir` that is not a plain folder name, or `theme.*` value that can
end its CSS declaration → 422; unresolvable `${VAR}` → refused; pinned field → 409; SSRF check on URL fields;
range checks; auth-provider lockout check; `*_env` names against allowlists. A
hand-edited file skips all of it.

**Runtime writes** land in `${STATE_DIR}/instance.yaml`, atomically (temp file
+ `os.replace`, `chmod 0600` before the rename). Only the sections in the
request are persisted, so static-only sections are not snapshotted and `${VAR}`
placeholders are not frozen into cleartext. `_EDITABLE_SECTIONS` is derived as
`_STATIC_EDITABLE_SECTIONS` (13) ∪ the root key of every editable switch — 24
in total — because a hand-kept list shipped omissions twice. Because the POST
validates only the section name, `editable=True` on one switch makes every key
in that section admin-writable.

**Write serialization.** Concurrent read-modify-write of the overlay is
serialized by `_overlay_write_lock`, a `threading.Lock` in `app/api/admin.py`
shared by the server-config editor, `/configure`, the Initial Workspace
Template endpoints and the artifacts summaries toggle. It is process-local —
its own comment calls a multi-worker deployment a documented limitation, while
`app/startup_guards.py` accepts `UVICORN_WORKERS > 1` on Postgres. The backend
state machine rewrites the same file under a different lock:
`write_backend_state` (`src/db_state_machine.py`), called in-process by
`app/api/db_state.py` and by the migrator subprocess, holds `MigrationLock` (a
`flock`), which the editor never takes. Every writer uses the same temp path,
`instance.yaml.tmp` (finding F19). The endpoint-pin and env-lock refusals run
before the lock, which is sound because the environment does not change while
the process runs.

**Live vs restart** comes from `_SECTION_BASELINE_EFFECT` in `app/api/admin.py`,
escalated per switch. Restart-bound today: `chat` (built once in
`create_app()`; `chat.concurrency_per_user` is the exception, resolved live), `auth` (OAuth clients), `server`, `corporate_memory.confidence`,
`session_analysis` (the scheduler builds its jobs once), `telegram` (a separate
process that reads the file at import).

---

## 6. Terraform → runtime

| Concern | Count | Examples |
|---|---|---|
| Project identity | 4 | `gcp_project_id`*, `customer_name`*, `region`, `zone` |
| VM topology & sizing | 2 objects, ~60 attributes | `prod_instance`*, `dev_instances` |
| Network, DNS, TLS | 6 | `firewall_ssh_source_ranges`, `acme_email`, `tls_mode`, `domain`, `domain_alias` |
| Images & channel | 8 | `image_repo`, `kai_agent_image`, `image_tag`, `upgrade_mode` |
| Secrets | 8 | `runtime_secrets`, `runtime_secret_env`, `oauth_secret_name_template`, `seed_admin_password` |
| Feature toggles | 7 + per VM | `studio_enabled`, `enable_datadog`, `chat_provider` |
| Monitoring | 8 | `enable_monitoring`, `alert_webhook_url`, `otlp_endpoint` |
| Policy | 4 | `config_endpoint_locks`, `llm_base_url_host_allowlist`, `data_source` |

\* required. `seed_admin_email` is the fourth required variable.

**The chain, five hops:** tfvars set `prod_instance` → the module merges
`prod` + `dev` (object attributes not declared on the type are *silently
dropped*) → one `templatefile()` renders the startup script → one heredoc
writes `/opt/agnes/.env` → `set -a; . .env; set +a` and `docker compose up -d`.

**A second, divergent path** leads to `instance.yaml`: `display_name`, `brand`,
`brand_short`, `theme`, `logo_svg`, `subtitle`, `copyright`, `favicon`,
`theme_colors`, `custom_scripts`, `home_route`, `studio_enabled` and
`data_source` are packed into `instance_branding_map`, base64-encoded, and
written to `/data/state/instance.yaml` **only when the file does not exist**.
`data_source.type` also gets an idempotent backfill for pre-existing VMs.

`runtime_secret_env` can now also be set **per VM** (a field on
`prod_instance` / `dev_instances`). It scopes which VM holds the value, not
which may read the secret: every VM in a module call shares one service
account, so the `secretAccessor` grant stays module-wide.

`COMPOSE_FILE` is itself a derived `.env` value, built by
`scripts/ops/agnes-compose-file.sh` from `database.backend` plus enabled
features, and reconciled against `.env` by the auto-upgrade every five minutes.
For `AGNES_TAG`, `SERVER_URL`, `AGNES_INTERNAL_URL`, `AGNES_TEMP_DIR` and the
watchdog webhook, an operator's hand edit in `.env` wins over Terraform — so a
plan can show a value the VM never adopts (finding F11).

**Compose overlays (13):** the base `docker-compose.yml` carries the real
content (41 inline names, `env_file` on 5 services); the rest are thin
switches — `.prod` (registry image), `.postgres` (app-state backend +
migrations), `.host-mount` / `.flat-mount` (disk topology),
`.postgres-host-mount`, `.tls`, `.gcp-logging`, `.mtier` (role split),
`.dev`, `.local-dev` (auth bypass), `.ci`, `.test`.

**GitHub Actions in this repo** consume 7 secrets (`GITHUB_TOKEN`,
`GCP_SA_KEY`, `TEMPLATE_REPO_TOKEN`, `RELEASE_CUT_APPROVE_TOKEN`,
`DEVIN_BRIDGE_TOKEN`, `SLACK_RELEASE_WEBHOOK`, `ANTHROPIC_API_KEY`) and 3
repository variables (`AR_LOCATION`, `AR_PROJECT`, `AR_REPO`).

---

## 7. Runtime and DB stores

**Files on the state disk:** the admin overlay; `.env_overlay` (secrets in
keyless mode); `upgrade-freeze-until` (read by a host cron with no DB access);
`.jwt_secret` / `.session_secret` / `.oauth_enc_key` (auto-generated when the
env var is unset).

**Config-bearing tables** (pairs are DuckDB + Postgres; PG-only raises a typed
501 on the DuckDB backend):

| Table | Configures | Backend |
|---|---|---|
| `table_registry` | per table: `query_mode`, `sync_schedule`, `server_only`, access policy, partitioning | pair |
| `source_connections` + `connection_secrets` | live connection coordinates; supersede `data_source.*` YAML once a row exists | pair |
| `user_groups`, `user_group_members`, `resource_grants` | RBAC as data | pair |
| `agents` | pinned model, `token_budget_monthly`, scope modes, memory mode | pair |
| `marketplace_registry`, `marketplace_plugins` | registered marketplaces, per-plugin kill | pair |
| `mcp_sources`, `mcp_source_oauth_clients`, `mcp_user_oauth_tokens` | MCP registration and OAuth | pair |
| `semantic_sources`, `semantic_models`, `metric_definitions` | the semantic layer | pair |
| `data_apps`, `data_app_tables` | per-app runtime, limits, encrypted secrets | pair / PG-only |
| `instance_templates` | overridable prompts + `source_mode` (editor vs git) | pair |
| `sso_config` | SSO singleton, encrypted secret, domain allowlist | PG-only |
| `system_secrets` | the vault | pair |
| `user_stack_subscriptions` and siblings | per-user stack membership | pair |

**Analyst side:** `~/.config/agnes/{config.yaml, token.json, sync_state.json}`;
per workspace `.claude/settings.json` (Agnes-owned hooks, statusLine, managed
commands; a model/permissions seed only when absent), `CLAUDE.md` from the
server, `CLAUDE.local.md` stub, `.claude/agnes/.env` (connector params, 0600),
and two different `sync_state.json` files with different schemas.

---

## 8. Secrets

**Two encryption keys, not one.** `AGNES_VAULT_KEY` is a Fernet key read from
the environment on every call (`app/secrets_vault.py`). Its state is three-way:
absent → an ephemeral process key and a warning, and writes refused with 409
unless `LOCAL_DEV_MODE`; invalid → a hard error; rotated → reads degrade value
by value to `None` with a warning, never raising. Separately,
`AGNES_OAUTH_ENC_KEY` (or `${STATE_DIR}/.oauth_enc_key`) encrypts only
`oauth_clients.client_secret` — a second irreplaceable key with its own loss
mode, documented only in its function's docstring (`app/secrets.py`).

**At rest:**

| Where | Protection |
|---|---|
| `/opt/agnes/.env`, admin overlay, `.env_overlay`, `agnes-vault.key` | plaintext, 0600 |
| `system_secrets`, `mcp_secrets`, `mcp_user_secrets`, `connection_secrets`, `data_apps.secrets_enc`, `sso_config`, MCP OAuth tokens | Fernet with `AGNES_VAULT_KEY` |
| `oauth_clients.client_secret` | Fernet with `AGNES_OAUTH_ENC_KEY`; rows written before encryption (no `enc:v1:` prefix) stay plaintext and are read verbatim until the client re-registers |
| `personal_access_tokens`, `setup_tokens`, reset / magic-link tokens, broker tickets, OAuth auth codes and access tokens | SHA-256 digest |

**`*_env` indirection.** A field named `*_env` holds the *name* of an env var,
resolved at use time. `src/orchestrator_security.py` keeps **six deliberately
disjoint allowlists** — connector `_remote_attach`, config-driven resolvers,
the anonymization HMAC key, the NER endpoint bearer (prefix rule), the semantic
git token, and overlay `${VAR}` bindings — because each consumer sends the
value to a different admin-chosen host. Each override replaces rather than
adds, and each getter subtracts the other boundaries' members back out.

**Delivery, Secret Manager → `.env`.** Terraform mints exactly three secrets
(JWT, session, Postgres password; `special = false`); the rest are referenced
by name. IAM is per secret on a dedicated VM service account, never
project-wide. Critical fetches abort the boot before `.env` is written
(Keboola token, JWT, session, Postgres, dispatcher key, kai-agent JWT);
optional ones fall back to empty (Google OAuth, Datadog key). Multiline values
are refused — sourced by `set -a; . .env`, their lines would run as commands;
a PEM or JSON value goes through the separate `runtime_secret_env_multiline`
input instead, base64-encoded and decoded app-side — and single-line values are escaped for `\ " $` and backtick. Two secrets
deliberately never enter `.env` because every container reads it: the Datadog
key (substituted by bash expansion, not `sed`, to keep it off argv) and the
Vertex service-account JSON. The kai engine's E2B key is no longer a Secret
Manager secret: it lives in the Agnes secrets vault, and the boot writes it
only into the engine's env.

**Self-minted on the VM.** Re-mintable ones (`SCHEDULER_API_TOKEN`,
`APPS_RUNNER_TOKEN`, `KAI_SANDBOX_GATEWAY_KEY`) are read back from `.env` and
simply re-minted on a VM recreate. Irreplaceable ones (`AGNES_VAULT_KEY`,
`DISPATCHER_PG_PASSWORD`, `KAI_AGENT_PG_PASSWORD`) have a keyfile on the data
disk with precedence keyfile > value already in `.env` > mint new. The key and
the ciphertext deliberately share a disk: the threat model is database dumps
and backups leaving the machine, not disk theft.

**The one-way valve.** No LLM key and no `AGNES_TOKEN` ever reach the chat
sandbox. It gets a loopback relay address and the hard-coded
`ANTHROPIC_API_KEY=sk-dummy-broker`. Broker tickets are stored as SHA-256,
pushed over stdin and held in memory only. `app/api/broker.py` injects the real
credential server-side, pins the upstream host, gates scope, replays the
request in-process through the same ASGI app so RBAC is live, and returns a
generic 502 on credential errors while the detail goes to the audit log.

**Leak prevention on the way out** is a key-name allowlist first, with a
value-shape backstop:

| Surface | Mechanism |
|---|---|
| `GET /api/admin/server-config` | masks to `***` / `<empty>`; boolean and numeric carve-outs derived from the registries |
| `POST /api/admin/server-config` | strips the sentinels before the merge, so a round trip cannot overwrite a secret with a placeholder |
| audit diff | computed on raw values, masked at emit — otherwise a rotation A → B collapses to "no change" |
| overlay export | *omits* rather than masks; `connectors` is a positive allowlist; shape backstop for PEM, JWT, URL userinfo, long opaque runs; `omitted_keys` reports what was dropped |
| support bundle | presence only (`{name: bool}`), from a hand-kept list of 20 names |

`docs/leak-matrix.md` is **not** about secrets — it is an RBAC persona ×
resource sweep.

**Rotation.** Vault-stored secrets rotate in place (`upsert`); `.env` needs a
restart; PATs revoke and reissue; the anonymization HMAC key must never rotate
by design. `AGNES_VAULT_KEY` has **no rotation path** (finding S1).

---

## 9. The fleet (`keboola/agnes-fleet`)

The fleet repo provisions customer instances: one GCP project and one
Terraform state per instance, GitHub Actions as the executor, Workload
Identity Federation instead of service-account keys.

**GitHub Actions credentials — five, all fleet-wide, none per instance:**

| Name | Authorizes | Reaches an instance? |
|---|---|---|
| `SMTP_PASSWORD` | the mail relay key every instance sends with | yes — Secret Manager → `.env` |
| `DATADOG_API_KEY` | agent submission key *and* provider auth | yes — to the agent's config file, not `.env` |
| `DATADOG_APP_KEY` | Datadog provider auth only | no |
| `AGNES_FLEET_MODULE_READER_TOKEN` | reading the private module at `terraform init` | no — never leaves the runner |
| `FLEET_WORKLOAD_IDENTITY_PROVIDER` | a variable, not a secret: the WIF provider name | no |

**How a GitHub secret reaches an instance:** step env `TF_VAR_smtp_password` /
`TF_VAR_datadog_api_key` → a sensitive root variable → a Secret Manager version
**in the instance's own project** → passed to the module **by secret name**
through `runtime_secret_env` → fetched by the startup script at boot. The value
therefore also lands in the Terraform state in the control bucket and in every
saved plan, and the plan job runs a pull request's own code with both secrets
in its step environment — both documented as accepted risks in the fleet repo's
decision records. A guard fails CI if an instance file so much as names either
secret.

**Secret Manager entries the fleet writes per instance — four of eight are not
credentials, and one of those is retired:**

| Entry | Value | Credential? |
|---|---|---|
| `<instance>-bootstrap-token` | generated, per instance | yes |
| `<instance>-kai-jwt-secret` | generated, per instance | yes |
| `<instance>-datadog-api-key` | fleet-shared | yes |
| `<instance>-smtp-password` | fleet-shared | yes |
| `<instance>-smtp-host` | the public relay hostname | **no** |
| `<instance>-smtp-user` | the literal `apikey` | **no** |
| `<instance>-smtp-from` | the sender address | **no** |
| `<instance>-kai-e2b-key` | retired — the module no longer reads it; the E2B key lives in the Agnes vault | **no** |

The fleet repo says so in its own words: the application reads mail settings
from its environment alone, the module's only way into that environment is a
secret, so the relay, user and sender "ride one because that is the channel".
The root cause is in *this* repo: **the module exposes no channel for non-secret
application settings**, so a consumer that needs one ships plain values through
`runtime_secret_env`. The module also creates `<instance>-jwt-secret`,
`-session-secret` and `-postgres-password`.

**`instances/<instance>.tfvars`** declares identity (`slug`), a release pin,
infrastructure shape (`region`, `zone`, `machine_type`, disks),
`seed_admin_email` (half application bootstrap, half IAM grant), `auto_upgrade`,
`kai_agent` (a feature flag that also swings infrastructure), `brand` /
`brand_short` / `theme` (pure application configuration, first boot only), and
`vm_revision` (a cache-buster nothing reads). `infra/instance/fleet.tfvars`
holds fleet constants, several of them application configuration: `kai_model`,
`acme_email`, `quota_contact_email`, `datadog_site`, `datadog_env_prefix`,
`smtp_host`, `smtp_user`, `smtp_from`.

**Values with more than one writer:**

- `brand` / `brand_short` / `theme` — the tfvars file writes them once, at first
  boot; afterwards only the admin UI does, and editing the file does nothing.
- `<instance>-smtp-*` and `-datadog-api-key` values — a human sets the GitHub
  secret or edits `fleet.tfvars`, Terraform writes the version. Rotating the
  relay key is a re-apply of every instance plus a reboot, not a merge.
- `/data/state/instance.yaml` on a running instance — three writers: the
  first-boot seed, a human (UI or root shell), and the app itself (rewrites
  `database.url` every boot, backfills `data_source.type`). Nothing in the fleet
  records its contents; the fleet's own runbook calls this "where the fleet is
  today, not where it is meant to stay".

---

## 10. Worked example: the instance name

The name a user sees on a page title comes from up to six places, decided in
this order by `get_instance_name` and `get_instance_brand`:

1. `instance.name` in the admin overlay, if set and not the placeholder
   `"AI Harness"` — there is no env override for it.
2. `instance.name` in the static base, same rule.
3. Otherwise, if the brand is customized, the brand:
   `AGNES_INSTANCE_BRAND` env > `instance.brand` (overlay > static) > `"Agnes"`.
4. Otherwise `"AI Harness"`.

Who writes those keys:

- **Terraform module**, day 1 only: `prod_instance.display_name` →
  `instance.name`, `brand` → `instance.brand`, `brand_short` →
  `instance.brand_short`, through the first-boot seed.
- **Fleet**, day 1 only: `instances/<instance>.tfvars` `brand` / `brand_short`
  → the module inputs above.
- **Fleet**, at every apply: the kai-agent persona
  `HOST_AGENT_IDENTITY = "You are <brand>, an AI data analyst."`, built in the
  fleet's Terraform and written in plaintext to the kai-agent environment.
- **Admin UI**, from day 2: `instance.name`, `instance.brand`,
  `instance.brand_short` in the overlay.
- **Operator**, any time: `AGNES_INSTANCE_BRAND` / `AGNES_INSTANCE_BRAND_SHORT`
  in `.env`, which then shadows the UI.

So an admin who renames the instance in the UI changes the page titles but not
what the engine calls itself, and cannot rename it at all on an instance where
someone set `AGNES_INSTANCE_BRAND`. Meanwhile the fleet's tfvars file still shows
the day-1 name and passes review.

---

## 11. Findings

**Configuration (F)**

| # | Severity | Finding | Where |
|---|---|---|---|
| F1 | High | `DATA_DIR` has three different silent defaults across ~44 call sites (`./data` 22×, `/data` 21×, `data` 1×). Inside a container `DATA_DIR=/data` is always set, so it is invisible; outside one, `src/db.py` resolves `./data` while `src/db_state_machine.py` resolves `/data` in the same process and the state directory splits. | `src/db.py`, `src/db_state_machine.py`, `app/utils.py`, `src/profiler.py` |
| F2 | High | On a Terraform-provisioned VM there is no static base at all: `config/instance.yaml` is gitignored, so it is not in the image, and nothing mounts it. The overlay is the only `instance.yaml`, built-in defaults fill every other section, and each process logs "serving BUILT-IN DEFAULTS" at ERROR at boot as normal operation. A genuinely failed static load looks the same, and `get_static_config_error()`, meant to surface it in the admin UI, has no caller. | `app/instance_config.py`, `config/loader.py` |
| F3 | High | `chat.*` is loaded from the overlay alone. A chat setting in `config/instance.yaml` is invisible to the runtime while `switch_value()` reports it; only four switches carry `runtime_view`, and the non-switch leaves (timeouts, spend caps, `max_session_tokens`, docker egress) are silently static-blind. The exception is `chat.concurrency_per_user`: `concurrency_cap` resolves it from the merged config on every session create. | `app/main.py`, `app/chat/config.py`, `app/switches.py` |
| F4 | High | 240 of 291 env names read in production code are not in the template, including security-relevant ones: `AGNES_INSECURE_SKIP_TLS_VERIFY`, `AGNES_DEBUG_AUTH`, `AGNES_BOOTSTRAP_TOKEN`, `AGNES_ADMIN_TOKEN`, `AGNES_CSRF_ORIGIN_ENFORCE`, `LOCAL_DEV_MODE`. | `config/.env.template` |
| F5 | Medium | The idiom `os.environ.get(X, "1").lower() not in {"0","false","no"}` makes every typo fall to the permissive side (`AGNES_CSRF_ORIGIN_ENFORCE`, `AGNES_DB_SELF_HEAL`, `AGNES_APPROVALS`). `app/switches.py` has the correct coercion and documents the trap. | `src/db.py`, `app/main.py`, `app/chat/runner.py` |
| F6 | Medium | Two *different* entries for one field in `AGNES_CONFIG_ENDPOINT_LOCKS` withdraw the pin entirely, so a duplicated Terraform variable silently unlocks the field. The comparison is on raw text, not `normalize_endpoint`: `https://connection.keboola.com` and `https://connection.keboola.com/` — one destination — withdraw the pin too (verified on `5cbc18487`). The likeliest source is the module itself: `pin_keboola_endpoints` generates the Keboola entries and `config_endpoint_locks` may repeat one. The stored YAML value stays underneath the pin. | `src/orchestrator_security.py` (`get_config_endpoint_locks`), `infra/modules/customer-instance/main.tf` |
| F7 | Medium | The same secret key can live in `.env_overlay` and in `system_secrets`; the vault wins at boot, but where a write lands depends on the state of `AGNES_VAULT_KEY` at that moment. | `app/secrets.py` |
| F8 | Medium | The GWS OAuth client has four writable sources (env, vault, `instance.gws.*`, `connectors."connector-gws".*`), and the resolver's docstring states a simpler order than the code. | `app/instance_config.py`, `app/api/connectors.py` |
| F9 | Medium | The email section is half-live: the relay is env-only, and `email.from_address` is read only as a fallback that `SMTP_FROM` shadows — which the fleet sets. The restart-effect table claims nothing reads the section. | `app/auth/_common.py`, `app/api/admin.py` |
| F10 | Medium | Once a `source_connections` row exists, `data_source.*` YAML edits are ignored with a deprecation warning, but the admin page still renders and accepts them. | `app/connections_seed.py` |
| F11 | Medium | For `AGNES_TAG`, `SERVER_URL`, `AGNES_INTERNAL_URL`, `AGNES_TEMP_DIR` and the watchdog webhook, a hand edit in `.env` wins over Terraform, with no drift signal back to the operator. | `startup-script.sh.tpl` |
| F12 | Medium | `editable=True` on one switch opens the whole section to admin writes, because the POST validates only the section name. | `app/switches.py`, `app/api/admin.py` |
| F13 | Medium | `seed_admin_password` is stored in Terraform state in plaintext when `enable_seed_password` is on. | `infra/modules/customer-instance/variables.tf` |
| F14 | Low | Managed prompts pick editor vs git per key, but the `base_sha` divergence check is written and never read. | `src/db.py`, `app/api/prompts.py` |
| F15 | Low | Three client-side sync-state files, two schemas. | `cli/config.py`, `cli/lib/pull_sync.py` |
| F16 | Low | Four places express "when does this run": `extraction.schedule`, per-connection crawl schedule, `table_registry.sync_schedule`, `agent_schedules`. | — |
| F17 | High | An unparseable overlay at first load fails open. An *unreadable* overlay makes the process refuse to start; an *unparseable* one only degrades — with no last-good config yet, the process continues on the static base (built-in defaults on a Terraform VM) and stores that as its last-good config. The defaults leave `auth.allowed_domain` empty; the Google provider then skips its domain check, so any Google account can sign in and self-provision, and the Microsoft provider admits the tenant's B2B guests the same way. | `app/instance_config.py` (`load_instance_config`), `app/auth/providers/google.py`, `app/auth/providers/microsoft.py` — tracked in TEAG-134 |
| F18 | Medium | Lock honesty covers 9 distinct leaves (§2 → Locked fields). The 39 editable switches declare their env var in the registry but are never marked `env_locked` nor refused, so with the env var set a save answers 200 and does nothing; the ~35 hand-rolled env/YAML pairs likewise. Four lock mechanisms each carry their own "is it set" rule (a blank value locks in two of them, not in the other two) and two 409 body shapes. | `app/api/admin.py` (`_known_fields_resolved`, `update_server_config`), `app/api/artifacts_admin.py` |
| F19 | Low | Overlay writes are serialized per process only: `_overlay_write_lock` is a `threading.Lock`, `write_backend_state` takes `MigrationLock` instead, and all writers share the temp path `instance.yaml.tmp`. With `UVICORN_WORKERS > 1`, or a backend migration concurrent with a settings save, one save can drop the other's change — including a `database.backend` flip — or fail on a temp file another writer already renamed. | `app/api/admin.py`, `src/db_state_machine.py` |
| F20 | Low | Code comments misdescribe the lock mechanism. `src/connection_resolver.py` says the repository's row decoder applies the endpoint pin, and `_CONNECTION_ENDPOINT_FIELDS` says the resolver does; neither does — it is enforced in the client constructors and refused on write in `connection_specs.py` (`endpoint_pin_refusal` explains why the decoder approach was dropped). `_apply_extraction_env_overrides` says `_EXTRACTION_ENV_LOCKS` is empty; it holds one entry. `_SUMMARIES_ENV` lists the same name twice. | `src/connection_resolver.py`, `src/orchestrator_security.py`, `app/api/admin.py`, `app/api/artifacts_admin.py` |

**Secrets (S)**

| # | Severity | Finding | Where |
|---|---|---|---|
| S1 | High | Vault key rotation is documented and does not exist: the docstring names `agnes admin vault rotate-key`, which is nowhere in `cli/`; there is no `MultiFernet` and no re-encrypt migration. Because reads degrade to `None`, a rotation shows up as silently missing secrets, not as an error. | `app/secrets_vault.py` |
| S2 | Medium | The startup script's Datadog block forbids `sed -e "s/…/$KEY/"` because it puts the value on argv; the Postgres password is later substituted with exactly that pattern via `sed -i`. | `startup-script.sh.tpl` |
| S3 | Medium | The write-path validator asserts every `*_env` reader re-checks the allowlist at use time; `distribution.object_store.{access,secret}_key_env` and `observability.conversation_export.headers_secret_env` use a bare `os.environ.get`. Safe today only because neither section is admin-editable. | `app/api/admin.py`, `app/instance_config.py`, `app/worker/kinds_conversation_export.py` |
| S4 | Medium | `AGNES_OAUTH_ENC_KEY` is a second irreplaceable key absent from `SECURITY.md`, the deployment `.env` recipe and the support-bundle list. | `app/secrets.py` |
| S5 | — | **Withdrawn after review.** OAuth auth codes and access tokens are stored as SHA-256 digests in both repositories, and lookups hash the presented value too. The earlier claim was read off the column type, not the code. | `src/repositories/oauth_clients.py`, `src/repositories/oauth_clients_pg.py` (`_hash`) |
| S6 | Medium | `AGNES_VAULT_KEY` is not a boot gate, though the module says the next iteration should make it one; an instance boots and fails with 409 on its first secret write. | `app/startup_guards.py`, `app/secrets_vault.py` |
| S7 | Low | `system_secrets` mixes prefixed names (`env_overlay/*`, `anonymization/*`) with bare ones in one keyspace; nothing validates against collision. | `app/secrets.py` |
| S8 | Low | The support bundle's 20 secret names are hand-kept with nothing keeping them in sync. | `app/services/support_bundle.py` |
| S9 | Low | VMs run with the `cloud-platform` scope and share one service account, so every VM in a module call can read every other VM's per-VM OAuth secret. Both are acknowledged in the module. | `infra/modules/customer-instance/main.tf` |

**Fleet (L)**

| # | Severity | Finding | Where |
|---|---|---|---|
| L1 | Medium | Four of the eight Secret Manager entries the fleet writes per instance are not credentials, and they cannot be told apart from the real ones by shape. Root cause: the module has no non-secret channel into the app environment. | `agnes-fleet: infra/instance/main.tf` |
| L2 | Medium | `brand` / `brand_short` / `theme` have two writers, and the tfvars one silently stops working after day 1 while still looking like the source of truth. The kai-agent persona is a third, apply-time copy of the brand. | `agnes-fleet: instances/*.tfvars`, `infra/instance/main.tf` |
| L3 | Medium | Fleet secrets end up in Terraform state and in saved plans, and the plan job running a pull request's code sees them — documented as accepted risk. | `agnes-fleet: .github/workflows/instances.yml` |
| L4 | Low | No fleet secret is per instance; rotating the relay key is a re-apply of every instance plus a reboot. | `agnes-fleet` |

---

## 12. What already works

- **The switch registry** — one declaration per knob, zero drift, docs and admin
  panel derived from it.
- **The first-boot seed** — Terraform states the day-1 value, the admin UI owns
  it afterwards, and a later apply cannot overwrite an admin's change.
- **The overlay fingerprint** — sibling processes see a save within seconds
  without a restart or shared state.
- **The derived editable-section list** — computed, not hand-kept.
- **The endpoint pin's enforcement point** — the credential clients' own
  constructors, so no caller can bypass it and a connection row written before
  the pin is still refused at use; plus a closed list of lockable paths and a
  typo'd path logged rather than silently ignored.
- **The `env_var` / `env_locked` / 409 contract** — one shape the panel
  and the API already share; it is the prototype of a `fleet-managed` key in
  the proposal.
- **The broker** — the sandbox never holds an LLM key or a durable token.
- **Per-field env-reference bindings and disjoint allowlists** — a secret
  allowed for one consumer cannot be moved into another's slot.
- **The audit diff on raw values** — a rotation is recorded as a change.
- **The fleet's per-instance generated credentials and its guard** that keeps
  secrets out of instance files.

---

## Method and limits

Mapped with parallel code-reading agents across both repositories, then
re-verified directly against `main` at `e58050e15` for every finding marked
High and for S1–S3. Env counts come from a regex over literal
`os.environ.get(...)`, `os.getenv(...)` and `os.environ["..."]` reads and are a
**lower bound**: `*_env` fields hold a variable *name* as data, so the surface
is not statically enumerable. Counts are rounded where the method is an
estimate.

## Related

- [`docs/CONFIGURATION.md`](../CONFIGURATION.md) — the per-knob operator reference.
- [Single-source configuration proposal](../superpowers/specs/2026-09-21-single-source-config-design.md) — what this map argues for.
- TEAG-52 — narrow what `instance.yaml` contains (related; see the proposal for the recommended order).
- TEAG-63 — update `instance.yaml` on running instances from Terraform.
- TEAG-134 — refuse to start on an unparseable `instance.yaml` overlay (finding F17).
- #193 — `instance.yaml` long-term direction: consolidate, shrink, or kill?
- #2532 — dropped the `instance.yaml` keys nothing reads (merged).
