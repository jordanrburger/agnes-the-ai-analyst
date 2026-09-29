# Single-source configuration — design proposal

**Status:** proposal — not yet approved; migration not designed.
**Date:** 2026-09-21, against `main` at `e58050e15`; the lock sections
(*Locks*, *Before the store*) added 2026-09-25 against `5cbc18487`.
**Builds on:** [configuration surface map](../../planning/configuration-surface-map.md) (current state and findings).
**Drawing:** [`2026-09-21-single-source-config.html`](2026-09-21-single-source-config.html).

## Problem

Agnes configuration is read from seven layers and written through five paths,
with five precedence levels and three exceptions to them. An environment
variable beats whatever an admin saved in the UI, so a knob pinned in `.env`
cannot be changed from `/admin/server-config`, and nothing tells the admin why.
About 440 environment variable names are read, 82% of the production ones are
undocumented, and the ~290 read outside the switch registry are hand-written
reads — about 35 of them `os.environ.get(...) or get_value(...)` pairs that
shadow a YAML key — which drift independently. The
fleet ships plain configuration through Secret Manager because the module
offers no other channel into the app environment, and values such as the
instance brand have two writers, one of which silently stops working after
day 1. The map lists the 32 findings this produces.

The problem is not that there are two places. It is that **both places can say
the same thing, and one silently wins.**

## Goals

- One place to read configuration and secrets from, one path to write them.
- Everything an admin can see is set from the UI and takes effect without a
  container restart.
- A value has exactly one writer; the UI never offers an edit that will be
  overwritten.
- Fleet-wide credentials stay in GitHub Actions but reach an instance through
  the same path as the UI, not a side channel.

## Non-goals

- The analyst workspace (`~/.config/agnes`, `<workspace>/.claude/`) — unchanged.
- The Initial Workspace Template tier — unchanged.
- The migration of running instances — the next step, designed separately.

## Decisions

1. **One store: Postgres.** Configuration and secrets live in the same
   database. The vault is already a table there, so a separate configuration
   store would be a second system. It also works where replicas do not share a
   filesystem.
2. **Terraform provisions infrastructure and tier 0, nothing else.** No
   branding, `home_route`, `data_source` or theme. Day 1 is configured through
   a first-run flow in the UI.
3. **No `*_env` indirection.** Application secrets are referenced by a vault
   key, never by the name of an environment variable.
4. **Rebuild hooks, not restarts.** A change bumps a generation counter;
   objects that are expensive to build are rebuilt on the event. Nothing in the
   UI says "requires restart".
5. **The fleet writes through the API.** Shared credentials stay in GitHub
   Actions; lane C (below) delivers them.

## Architecture

### Two tiers that do not overlap

**Tier 0 — bootstrap, in the environment.** The values that locate and open
the store, so they cannot live in it:

| Key | Why it cannot be in the store |
|---|---|
| `DATA_DIR`, `STATE_DIR` | where the instance is on disk |
| `DATABASE_URL` | the address of the store itself |
| `AGNES_VAULT_KEY` | without it the encrypted half of the store cannot be read |
| `AGNES_ROLE`, `AGNES_WORKER_LANES` | decide what the process is before it reads anything |
| `AGNES_COORDINATION_BACKEND`, `AGNES_REDIS_URL` | the startup guard needs them before the app is built |
| `JWT_SECRET_KEY`, `SESSION_SECRET` | must be shared and explicit across processes; checked at startup |
| `AGNES_BOOTSTRAP_TOKEN` | lane C authenticates with it, so the instance must know it before anything is in the store |

Written only by Terraform (or the operator on a self-hosted install), changed
only by a deploy. Container-shape values that Agnes never reads —
`AGNES_PG_SHARED_BUFFERS`, `*_MEM_LIMIT`, `*_CPUS` — leave the product's
configuration surface entirely and belong to compose.

**The store — everything else.** Written through one API — by the UI, the
CLI and the fleet alike — and read everywhere.

Tier 0 and the store are **disjoint sets of keys**. Nothing in tier 0 overrides
a store key, so the question "why doesn't my change stick" stops having an
answer.

### The key registry

The switch registry in `app/switches.py` is today's only zero-drift surface:
one declaration per knob holds the env name, YAML path, type, default,
editability and restart effect. The proposal extends that pattern to **every**
key. A declaration holds:

- the key and its type;
- the default (in code — the store holds only overrides);
- validation;
- whether it is a secret (routes the value to the vault);
- who owns it (`admin-owned` by default, or `fleet-managed`);
- the rebuild hook to run when it changes.

The registry drives four consumers at once: it **generates the UI**,
**validates writes**, **supplies defaults** and **triggers rebuilds**.
Editability becomes a property of the key, not of the section name, which also
closes today's gap where `editable=True` on one switch opens a whole section.
Narrowing configuration becomes deleting registry entries.

### Store

- `config_values` — one row per key: value (JSON), `updated_at`, `updated_by`,
  owner (`admin-owned` | `fleet-managed`). Only overrides of the default are
  stored, so "what is actually configured" is a short, finite list.
- `secrets` — the existing vault (Fernet, key from tier 0). A secret key's
  `config_values` row holds only a presence marker.

### Write path — exactly one

`POST /api/admin/config`: validate against the registry → write the store
(secrets to the vault) → audit → bump the generation → publish on the existing
pub/sub channel. The admin UI, `agnes admin config` and the first-run flow all
call it; so does the fleet (lane C). A write to a `fleet-managed` key from any
caller but the fleet is refused.

### Read path — exactly one

`config.get(Keys.INSTANCE_NAME)` — a typed accessor. Secrets resolve through
the vault transparently. Each process caches by generation.

### Change propagation

A write bumps the generation and publishes it. Every process invalidates its
cache and runs the rebuild hooks of the changed keys. Hooks swap the rebuilt
object at a request boundary, never mid-request — an OAuth client or HTTP
session in use by a live request is not torn down underneath it.

### Precedence

**Default in code < override in the store.** Two levels, no exceptions.

### Locks

Today "locked" means "something other than the overlay decides this value and
the editor knows it". Four mechanisms implement that, for 9 distinct leaves in total
(map → *Locked fields*): the credential-endpoint pin
`AGNES_CONFIG_ENDPOINT_LOCKS`, two per-section env-lock tables (`extraction`,
`support`) and one endpoint-local check (artifacts summaries). Every other
env-decided value — the 39 editable switches included — is silently shadowed instead
(F18). In the target state a lock is not a precedence rule but **ownership**:
the registry says who may write a key, the write path refuses everyone else,
and there is only ever one value, so nothing needs overriding at read time.

Today's implementation is the prototype and fixes four requirements the store
must keep:

1. **One refusal contract.** `GET` marks the key `env_var` + `env_locked`; the
   panel renders it read-only; a write answers `409 field_locked_by_deployment`
   even when the value is unchanged. The admin panel renders from that shape
   and the 409 body is a public API response, so the store keeps it for every
   write to a key the caller does not own, with `env_var` replaced by the
   owner.
2. **A security lock is only as strong as whoever can clear it.** The endpoint
   pin exists so that an *admin* cannot redirect a server-held credential they
   never see in clear. The earlier wording here — "a lock is a flag on the
   row" — would let that admin clear the flag through the same API. The five
   endpoint keys therefore have to be `fleet-managed`, written by a credential
   the admin role cannot read or use, which makes open question 4 a
   prerequisite rather than a detail. On a self-hosted install without a fleet
   the pin needs another owner (open question 5); until one is chosen it stays
   in tier 0.
3. **The lock follows the credential, not the key.** An endpoint also lives in
   `source_connections` rows, which are not registry keys; a pin that governed
   only the config key would protect a value nothing reads once a connection
   row exists (the lesson of PR #2636). The pin is enforced today in the
   Keboola and Databricks client constructors and refused on write in
   `src/connection_specs.py`, and both checks stay, reading the pin from the
   store. The registry needs a way to declare that a key constrains rows of
   another table.
4. **URL-typed keys compare normalized.** `normalize_endpoint` exists; the
   lock parser does not use it (F6). The registry's validation for a URL type
   applies it on write and on comparison.

### SDK environment contracts

A library that wants an environment variable (the Anthropic SDK reading
`ANTHROPIC_API_KEY`) receives the value explicitly from the store where its
constructor accepts one. Today's boot-time vault → `os.environ` bridge stays
only for libraries that cannot take an explicit value, as the single
documented adapter.

## The fleet

The fleet keeps its five GitHub Actions credentials — they are fleet-wide and
no customer admin should type them. What changes is how they reach an
instance, and that plain values stop riding the secret channel.

| Lane | Channel | Ends in |
|---|---|---|
| **A — host credentials** | Secret Manager → the agent's own config file, never `.env` | the host, outside the app (`datadog-api-key`) — unchanged |
| **B — bootstrap** | Secret Manager → `.env` | tier 0 (JWT, session, Postgres, vault key) |
| **C — application** | `POST /api/admin/config`, authenticated with the existing per-instance bootstrap token | the store: the relay password to the vault; relay host / user / sender to `config_values` |

Lane C is the whole change. It also removes today's exposure of fleet secrets
in Terraform state, saved plans and the pull-request plan job.

### Ownership ends the split-brain

A key is either **`fleet-managed`** — the fleet asserts it on every apply, and
the UI shows it read-only with a note saying where it is changed — or
**`admin-owned`**, the default, which the fleet never touches. No key has two
writers. Branding is admin-owned: it is the customer's presentation choice,
not a fleet parameter. Only what must be uniform across the fleet — the mail
relay and telemetry routing — is fleet-managed. The kai-agent persona
(`HOST_AGENT_IDENTITY`) is derived from the brand in the store at read time,
not baked in at apply time.

### What stops being sent through Secret Manager

| Today | What it is | Where it belongs |
|---|---|---|
| `<instance>-smtp-host` | the public relay hostname | `config_values`, fleet-managed |
| `<instance>-smtp-user` | the literal `apikey` | `config_values`, fleet-managed |
| `<instance>-smtp-from` | the sender address | `config_values`, fleet-managed |
| `<instance>-kai-e2b-key` | `placeholder-not-in-use` | removed — validation should not require it |
| `<instance>-smtp-password` | credential | the vault, via lane C |
| `<instance>-datadog-api-key` | credential, host | stays in lane A |
| `<instance>-bootstrap-token` | credential, per instance | stays — lane C authenticates with it |
| `<instance>-kai-jwt-secret` | credential, per instance | tier 0 |

Eight entries become four, and all four are credentials — a reader of an
instance's project can tell from the shape which ones are secrets.

The seed step should be **idempotent and runnable on its own**, not only as
the last step of provisioning. Then it doubles as the tool that repairs an
instance whose configuration drifted and rotates the relay key across the
fleet without re-applying every instance.

## What goes away

| Mechanism | Why it is no longer needed | Findings it closes |
|---|---|---|
| `${VAR}` interpolation, `AGNES_CONFIG_OVERLAY_ENV_REFS` | secrets are referenced by vault key | — |
| six `*_env` allowlists | the "field holds an env var name" class disappears | S3 |
| `AGNES_CONFIG_ENDPOINT_LOCKS` and the three other lock mechanisms (`_EXTRACTION_ENV_LOCKS`, `_SUPPORT_ENV_LOCKS`, `_SUMMARIES_ENV`) | a lock is the key's owner in the registry; the endpoint keys become `fleet-managed` (see *Locks* — not a flag an admin can clear) | F6, F18, F20 |
| `_overlay_write_lock` (per process) and `MigrationLock` on the overlay file | one write path, one database transaction per write | F19 |
| static base + admin overlay files, deep-merge, file fingerprint | default in code + override in the store; writes validated before they land | F2, F3, F8, F17 |
| `.env_overlay` and keyless mode | one secret store; the key state at write time no longer matters | F7 |
| first-boot seed | Terraform does not state application configuration | F10, L2 |
| `restart_required`, `_SECTION_BASELINE_EFFECT` | rebuild hooks remove the second class of behaviour | — |
| ~290 hand-written env reads (~35 of them env/YAML pairs) | one typed accessor; docs derived from the registry | F1, F4, F5 |
| plain values in Secret Manager, env-shadowed mail settings | lane C and `config_values` | F9, L1, L3 |

## Costs and risks

- **Vault key rotation becomes a prerequisite, not a deferred debt.** Today
  only part of the secrets live in the vault; in the target state all of them
  do. Losing or rotating the key loses every credential, and because reads
  degrade silently to `None` it would show up as a broken instance with no
  error (finding S1). `MultiFernet` and a re-encrypt migration must land
  **before** any secret moves.
- **Configuration is unreadable without the database.** Replace the `cat`
  affordance with `agnes admin config dump` and a read-only snapshot the
  server writes to disk after every change — never read at runtime, only for
  debugging and disaster recovery.
- **A database outage is now a configuration outage.** Tier 0 must be enough
  for the process to start and report clearly what it is missing.
- **The first-run flow becomes load-bearing.** Day 1 no longer comes from
  Terraform, so a fresh instance needs a usable default state and must refuse
  to serve until setup is complete.
- **Rebuild hooks are new machinery** and need the request-boundary swap.
- **Lane C needs a running instance and a valid bootstrap token**, so
  provisioning is apply plus seed, not apply alone.
- **Moving the endpoint pin weakens it if ownership is wrong.** Today it sits
  in the environment, out of an admin's reach by construction. In the store it
  is only as strong as the fleet credential (open question 4); the pin must not
  move before that credential exists.

## Before the store

The migration is not designed, and TEAG-52's reasoning applies: resolution
work done under the file overlay is rewritten once the store lands. Three lock
fixes are exceptions, because each derives from something that survives the
move or corrects a behaviour that is wrong today. Recommended, not decided:

1. **Extend the existing lock contract to the switch registry (F18).** A pass
   beside `_apply_extraction_env_locks` marks every editable switch whose
   `env_var` is set, and the save path refuses it with the same 409. It is
   derived from `Switch.env_var`, so it needs no new table and becomes the
   registry's ownership check later. It turns 39 silent no-op saves into
   visible refusals. The ~35 hand-rolled env/YAML pairs stay out of scope:
   each would need declaring first, which is the registry work itself.
2. **Compare lock entries through `normalize_endpoint` (F6).** One line in
   `get_config_endpoint_locks`; a trailing slash stops unpinning a credential
   endpoint.
3. **Make overlay writes exclusive across processes (F19)** — one `flock`
   shared by `_overlay_write_lock`'s holders and `write_backend_state`, and a
   per-writer temp name. Only if a multi-worker API or a migration during
   normal operation is actually run; otherwise the store removes it.

## Relation to existing work

- **TEAG-52 — narrow what `instance.yaml` contains.** Related, not solved by
  this proposal. Recommended order: **clean up resolution first, then narrow.**
  Dead-key removal (#2532) was cheap and independent and is already merged.
  The remaining TEAG-52 steps — the scheduler rebuilding on an overlay change,
  restart-to-live fixes, live chat config — are resolution work: done under
  today's file-overlay-plus-fingerprint model they would be rewritten once the
  store moves to Postgres with a generation counter and pub/sub. Once the
  registry exists, narrowing is deleting registry entries, which is mechanical
  and checkable — and TEAG-52's last acceptance criterion, the written list of
  keys that stay, *is* the registry.
- **TEAG-63 — update `instance.yaml` on running instances from Terraform.**
  This proposal points the other way: Terraform stops writing application
  configuration and the fleet writes through the API (lane C), with
  fleet-managed keys shown read-only. Whether lane C replaces TEAG-63 is an
  open decision.
- **#193 — `instance.yaml` long-term direction: consolidate, shrink, or kill?**
  This proposal's answer: consolidate into one store, shrink through the
  registry, kill the overlay file.

## Open questions

1. **Does lane C replace TEAG-63?**
2. **The DuckDB app-state backend.** Under the A3 ratchet new app-state is
   Postgres-only and a PG-only feature answers a typed 501 on the frozen DuckDB
   backend. Configuration cannot answer 501 — the process needs it to start.
   Either the store waits until the DuckDB app-state backend is retired, or
   DuckDB instances keep the file overlay until then, which is the second code
   path this proposal exists to remove. Sequencing after the retirement is the
   cleaner option.
3. **Registry shape.** Extend `app/switches.py` in place, or introduce a new
   module and migrate the 40 switches into it.
4. **What the bootstrap token may do.** Today `AGNES_BOOTSTRAP_TOKEN` only unlocks the one-time bootstrap (`app/auth/router.py`). Lane C would have it authorize ongoing writes to fleet-managed keys — a wider grant for a credential the seed admin can also read. The alternative is a dedicated fleet credential, scoped to fleet-managed keys only. Because the credential-endpoint pins become fleet-managed (see *Locks*), a credential the seed admin can read would let the admin lift the pin — the dedicated credential is the only option that keeps it a lock.
5. **Self-hosted installs without Terraform.** Tier 0 is then a hand-written
   `.env`; the first-run flow covers the rest. Confirm that is sufficient, and
   decide who owns the fleet-managed keys there — for the endpoint pins, a
   tier-0 variable is the current answer.
