# Semantic layer

A semantic model describes what your data *means* — which datasets exist, what
their columns are, how they join, and which metrics are computed from them.
Agnes stores one as a document in the [Apache Ossie](https://ossie.apache.org/)
format (incubating; the vendor-neutral successor to the Open Semantic
Interchange initiative), and derives its own flat tables from it.

> **The document is the owner.** `metric_definitions`, `glossary_terms` and
> `column_metadata` are projections of a stored document and can be regenerated
> from it. That is what lets fidelity improve later without a migration: an
> attribute Agnes does not surface yet is still *in* the document.

Design rationale:
[`superpowers/specs/2026-08-13-open-semantic-layer-contract-design.md`](superpowers/specs/2026-08-13-open-semantic-layer-contract-design.md).

---

## What a document looks like

```yaml
version: "0.2.0.dev0"
semantic_model:
  - name: retail
    ai_context:
      instructions: Use for order-level revenue questions.
      synonyms: [sales, orders]
    datasets:
      - name: orders
        source: "db.public.orders"
        primary_key: [order_id]
        fields:
          - name: order_date
            datatype: Date
            dimension: {is_time: true}
            expression:
              dialects:
                - dialect: ANSI_SQL
                  expression: order_date
    relationships:
      - name: orders_to_customers
        from: orders
        to: customers
        from_columns: [customer_id]
        to_columns: [id]
    metrics:
      - name: revenue
        datatype: Decimal
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: SUM(amount)
```

### Power BI models

Part of the `semantic_ossie_0_3` switch (`semantic_layer.ossie_0_3_enabled`, off by
default), an `upload` source with
`adapter: powerbi_tmsl` takes one TMSL `model.bim` per entry in
`config.documents` and composes an Ossie `0.3.0.dev0` document
(`src/semantic/powerbi_tmsl.py`). A `createOrReplace` or `database` wrapper
around the model is read too.

`adapter: powerbi_tmdl` reads a Power BI project in TMDL (the
`<name>.SemanticModel/definition/` folders of a PBIP): a `git` source reads every
`**/*.tmdl` file of the clone (override with `config.glob`), an `upload` source
takes `config.files` as `{path: text}`. The files are grouped by their
`.SemanticModel/definition/` folder, so one repository can hold many models, and
each group is parsed (`src/semantic/powerbi_tmdl.py`) into the TMSL shape and
converted by the same code as a `model.bim`, so the output is identical. A
table's source expression comes from its partition or, for an incremental
refresh table, from the refresh policy.

The admin API accepts Power BI source registration while the switch is off;
the web form hides those formats. If the adapter refuses a manual sync because
the switch is off, the API returns HTTP 409 (`feature_disabled`) with a hint
naming `semantic_layer.ossie_0_3_enabled`.

| Power BI | Ossie document |
|---|---|
| table | dataset, `source: powerbi:<table>` (never guessed from Power Query) |
| column | field; a calculated column is declared in `DAX`, others in `ANSI_SQL` |
| measure | model metric in `DAX`, `AGNES.dataset` names its table |
| active relationship | relationship, many side `from`, one side `to` |
| inactive, many-to-many, or to a table left out | not a relationship; listed in the model extension |
| private, auto date and calculation group tables | left out; listed in the model extension |

Roles with their filter expressions, perspectives, cultures, shared M
expressions, hierarchies, KPIs, partitions, hidden state and formats are kept in
the `AGNES` extension (`{"_v": 1, "powerbi": {...}}`) of the model, dataset,
field, metric or relationship they belong to. Nothing reads the roles or the
partitions yet; they are stored so a later step can propose table links and
table access policies without re-parsing the model.

A metric whose only expression is DAX, MDX, Tableau or MAQL is *definition
only*: Agnes cannot run it anywhere, so it is not written to the metric list,
`get_semantic_context` returns it with a reason that says so, and the sync
report lists it under `definition_only`. A `NULL` or `BLANK()` placeholder is
treated the same way. Such a metric is never counted as running server-side.

What an agent reads from an imported model (`get_semantic_context`): a listing
leaves hidden datasets and metrics out and reports the count as
`hidden_omitted`; asking for one by name returns it with `hidden: true`. A full
dataset adds `not_joinable`, one line per inactive or many-to-many relationship
that touches it, and a `format` on fields and metrics that have a Power BI
format string. Hidden columns stay in the dataset because relationships often
join on them, and carry `hidden: true`.

### Ossie 0.3.0

Off by default, the `semantic_ossie_0_3` switch (`semantic_layer.ossie_0_3_enabled`
in `/admin/server-config`, no restart) makes Agnes also accept the current
schema, `0.3.0.dev0`. There the document *is* the model: `name`, `datasets`,
`relationships` and `metrics` sit at the root, with no `semantic_model` list.
Agnes stores it wrapped as `{version, semantic_model: [model]}`, so every reader
sees the shape above. That wrapped form is Agnes's own: it is read back from
a stored model, and an upload in that form is refused. Metrics declared on a
dataset move to the model's `metrics` and keep their dataset as an AGNES
binding, so they resolve against its table. A name already used on the model
or another dataset is renamed `<dataset>_<name>`.

- Each stored model carries the version of the translator that produced its
  parsed form (`semantic_models.translator_version`, Postgres only). When Agnes
  ships a better translator, every source sync first re-reads the stored
  document text of each model with an older translator and rewrites its parsed
  form and projection, without a fetch. Detached models are left alone.

- A document that says `0.2.0.dev0` but has `datasets` at the root and no
  `semantic_model` list is a draft snapshot, which is what the Apache Ossie Power BI
  converter writes. With the switch on it is read as `0.3.0.dev0` and stored under
  that version; its text is kept as it came.
- `0.2.0.dev0` documents, stored or incoming, are read exactly as before. Nothing
  is rewritten; turning the switch off loses nothing.
- With the switch on, any version other than the ones the instance accepts is
  refused with a message naming the accepted versions and the declared one. With
  it off the messages are today's.
- A document already stored, such as the one annotation approval re-checks, and
  `agnes semantic-model validate` (offline, no instance configuration to read)
  accept both versions whatever the switch says. `get_semantic_schema`
  reports the `spec_version` it serves and the `accepted_versions`.
- A dialect is any non-empty string. Only `ANSI_SQL` (and the dormant `DUCKDB`)
  runs locally; `DAX` is kept as a readable definition and never spliced into
  a local query. The 0.3 `sql` key and an `OSSIE_SQL_2026` entry in `dialects`
  (the form the Power BI converter writes) are read as `ANSI_SQL` when they
  pass the SQL gate (a parse, a function allow-list and no catalog listing) and
  are otherwise kept as a definition.
- A 0.3 document may carry extensions as `nonportable_extensions` with `data`
  as an object (the form upstream Ossie uses since 2026-11-18) or as
  `custom_extensions` with `data` as a string. Validation reads the first as
  the second, so stored documents and every reader keep one shape.
- The Keboola, Snowflake and Databricks adapters keep emitting `0.2.0.dev0`.

Three shapes trip people up, all enforced by the schema:

- `datasets` is required and must be non-empty. A model with `datasets: []` is
  not a valid document.
- `custom_extensions[].data` is a **JSON-encoded string**, not a nested mapping.
  Write it with `json.dumps`, read it with `json.loads`.
- `expression` is required on a field. A plain column still needs a
  pass-through expression naming itself.

Agnes-specific attributes (registry ids, `query_mode`, constraint and glossary
payloads that core Ossie has no slot for) travel in `custom_extensions` under
the Agnes vendor name — never as new top-level keys, which the schema rejects.
A metric may set two keys this way: `dataset`, the table it binds to (an Agnes
table id or a source-specific identifier the adapter resolves), and
`display_name`, an explicit human-readable name:

```yaml
metrics:
  - name: actual_hours
    custom_extensions:
      - vendor_name: AGNES
        data: >-
          {"dataset": "in.c-shop.timesheets", "display_name": "Actual Hours Logged"}
```

Core Ossie's `Metric` has no display-name field of its own — only `name` (the
identifier) and `description` — so without `display_name` the projector shows
`name` verbatim wherever a metric needs a label (chat landing's starter
questions, `GET /api/metrics`). An id-like `name` (`actual_hours`, no spaces)
is humanized as a fallback (`Actual Hours`); a `name` already written as a
title (`Monthly Recurring Revenue`) is left as-is. `display_name` always wins
when set — it is the only way to give a metric a name the humanizer cannot
guess (an acronym, a business term with its own capitalization).

## Sources

A source is where documents come from. Three kinds:

| Kind | Config | What happens |
|---|---|---|
| `git` | `repo_url`, `ref`, `glob`, optional `token_env` | Shallow-clone, read every file the glob matches, containment-checked against the clone root |
| `upload` | `documents` | Documents handed over directly (admin API / CLI) |
| `connection` | connector-specific | The adapter fetches from a configured data-source connection |

```bash
agnes admin semantic source add --kind git \
  --name "Finance models" \
  --repo-url https://example.com/semantics.git \
  --ref main --glob 'semantic/**/*.yaml'

agnes admin semantic source sync <source-id>
```

A sync that cannot fetch **fails loudly and imports nothing**. This matters more
than it sounds: an empty document list legitimately means "upstream deleted
everything", which prunes. A failed clone must never be able to present itself
as an empty source, so the error is recorded on the source row and re-raised.

### What a git source is allowed to reach

`repo_url` and `token_env` are admin-writable, the clone reads that env var,
and git's credential helper is scoped to whatever host the URL names — so
unguarded, the pair is a way to post a server secret to an arbitrary host.
Three checks run before any egress, in `src/semantic/transports.py`
(`validate_git_config`) and again at `POST`/`PUT /api/admin/semantic-sources`
so an admin is refused at write time rather than in a sync error a week later:

| Check | Default | Operator control |
|---|---|---|
| URL scheme is `https`, `ssh`, `git+ssh` or `git@host:org/repo` | enforced | not configurable — `ext::` runs a command, `file://` reads the server's disk |
| `token_env` is a known git-credential name | `AGNES_SEMANTIC_GIT_TOKEN`, `GIT_TOKEN`, `GITHUB_TOKEN`, `GITLAB_TOKEN`, `BITBUCKET_TOKEN` | `AGNES_SEMANTIC_GIT_TOKEN_ENVS` (CSV; **replaces** the default set) |
| Repository host is pinned | unpinned, with a warning logged whenever a credential is used | `AGNES_SEMANTIC_GIT_HOST_ALLOWLIST` (CSV of `host[:port]`) |

Both allowlists are siblings of the connector-ATTACH ones in
`src/orchestrator_security.py` and deliberately do **not** share membership
with them: a Keboola storage token or a Databricks PAT is never a git
credential, and an operator's ATTACH host pin is about DuckDB endpoints, not
git remotes. Names belonging to another boundary are subtracted out even if an
override lists them.

A public repository with no credential needs no configuration — the common
case still works out of the box.

A private repository takes its credential from the vault. With the
`semantic_source_vault_token` switch on (`features.semantic_source_vault_token_enabled`),
an admin stores the access token on the source (the **Set token** action on
`/admin/semantic-sources`, the token field of **Add semantic source**, or
`agnes admin semantic source set-secret <id> --token-stdin`) and no operator
has to name a server environment variable or recreate the VM. The token is a
`system_secrets` row named `semantic_source/<id>/git_token`, encrypted at
rest, write-only and never shown again; the source summary reports only
`secret_stored`. A sync resolves the credential in this order: the vault token
of that source, then the variable named by `token_env`, then none. The vault
token goes through the same two host checks as `token_env`:

| Check | Applies to a vault token |
|---|---|
| URL scheme | yes, before any egress |
| Repository host is pinned | yes — `PUT …/secret` is refused `400` when `AGNES_SEMANTIC_GIT_HOST_ALLOWLIST` is set and the host is not on it, and the transport re-checks on every sync; with no pin the same "credential with no host pin" warning is logged (naming "vault token", never the value) |
| `token_env` allowlist | not applicable — no environment variable is read |

Because the value cannot be read back, changing the host of `config.repo_url`
removes the stored token (re-enter it for the new host), and so does deleting
the source. `token_env` stays as the advanced fallback; with the switch off it
is the only way to give a source a credential.

### Scheduled refresh

Every registered source — regardless of kind — is also synced automatically by
`POST /api/admin/run-semantic-sources-refresh`. The sweep runs on the cadence
set by `SCHEDULER_SEMANTIC_SOURCES_REFRESH_INTERVAL` (default 1 h) and syncs
each source only when it is due: `config.sync_interval_hours` (1, 6, 12, 24 or
168; default 6) after its last successful sync, or at once after a failed or
skipped one. `0` means the sweep never syncs it and only a manual sync does;
the Keboola sync started by a sign-in also leaves such a source alone
(`sync_semantic_layer(skip_manual_only=True)`), while an admin's explicit
Keboola refresh still syncs it. A
source that is not due is reported as `skipped_not_due` with the time of its
next sync, and its row is left as it was. One failing
source never stops the sweep over the rest; each source's own
`last_sync_at`/`last_sync_status`/`last_sync_error` (surfaced on `GET
/api/admin/semantic-sources` and in Health, below) still reflects only its own
outcome.

### Choosing which models a source syncs

A source imports every model its upstream holds unless its config narrows it
(`src/semantic/model_filter.py`):

| Key | Effect |
|---|---|
| `include_models` | only these model names are imported; a model added upstream later is not |
| `exclude_models` | these model names are never imported |
| `exclude_objects` | per model name, the `datasets`, `fields` (`dataset.field`), `metrics`, `relationships` and `glossary` terms left out of the stored document |

The filter runs on the fetched documents before the importer sees them, in both
writers of a Keboola source's rows: `import_source` and the Keboola
login-triggered sync (`_sync_one_source`). It reads every model of a document:
each entry of `semantic_model`, or the document root when the model sits there
(0.3 documents, Power BI). A document that fails validation is never filtered,
so the importer still sees the failure and holds back its prune. A model whose
every dataset is left out counts as a left-out model, because a model without
datasets is not a valid document. A file holding several models is stored as
one row named after its first model, so leaving out that first model stores
the file under the next model's name: a new row, and the package and dataset
links set on the old row have to be set again. The models dropped from a
rewritten file are pruned from the projection by identity.

A left-out model is treated as a model upstream no longer has: `delete_missing`
prunes it and its projection (metrics, glossary terms, column descriptions) is
pruned by identity (`projection.prune_model`). A dataset left out of a kept
model also drops its column descriptions (`projection.prune_dropped_tables`).
The full-wipe guard (`safe_prune`) does not hold back a prune when the filter
itself removed metrics or glossary terms, because then the upstream answered
with them and the empty category is the admin's choice. While the scope holds a
detached model, the projection prune is narrowed to the models it carries, so a
detached model keeps its edited definitions whether or not the filter leaves
it out; a detached model the filter leaves out is not marked missing either.

A left-out object is removed from the model's document, which is then dumped
back to YAML and stored like any other content change. A left-out dataset also
removes the relationships that join it and the metrics that read it: a metric
reads a dataset when an expression in any dialect names it as `dataset.` or its
Agnes extension binds it (`dataset` or `table`) to the dataset's `source`. A
left-out field removes the relationships that join on it and the metrics that
read it as `dataset.field`, or by its bare name when the metric is bound to that
dataset. Metrics kept in the Agnes extension because their dialect is unknown
are described and filtered like the others. `POST /api/admin/semantic-sources/preview` returns each
model's objects with the datasets and fields each metric reads, so the admin
page shows what an exclusion takes along before it is saved.

The settings are written as top-level fields of `POST`/`PUT
/api/admin/semantic-sources` (merged into the stored config, so a settings-only
update keeps the transport config and the Agnes-managed `provenance`), by
`agnes admin semantic source update` and by the MCP tool
`semantic_source_update`; `agnes admin semantic source preview` and
`semantic_source_preview` show the result. They are stripped from the config
before it reaches an adapter.

### Did the sync actually bring anything back?

`last_sync_status='ok'` answers "did the fetch work", never "did it import
anything" — a `connection` source scoped at a database with no semantic
content syncs green forever while owning zero models, which reads exactly
like a healthy source. Every surface that shows a source's sync state
therefore also shows **`owned_model_count`**: `GET
/api/admin/semantic-sources` (list, single-source `GET`, and the `POST`/`PUT`
responses, so every shape matches), the `sources` block of the health report,
the **Models** column on `/admin/semantic-sources`, and `agnes admin semantic
source list`.

A source that synced OK and still owns nothing is the finding, and it is
reported as one: amber on the page, a named line in the CLI listing, and its
own **"Sources that synced but imported nothing"** section in the health
report (page + CLI). Never with error styling — the fetch worked, so nothing
failed — and never for a source that has not synced at all: owning nothing
before the first run is "has not run", not "imported nothing".

The count is derived at read time, never stored: it counts `semantic_models`
rows stamped with the exact `(source, source_ref)` provenance this source's
imports write under (`src/semantic/ownership.py`). "Owns" means that and
nothing more — in particular it is **not** "its next sync could delete this
many": the prune is keyed on the same pair but is narrower (it skips
`sync_mode='detached'` rows on Postgres, and a `safe_prune` source skips the
prune entirely on a run that produced no valid document).

Invalid documents count as owned: the count answers "did this source bring
anything in", and whether what it brought in parses is a separate question
the health report's `invalid_models` already answers. A source whose
`config.provenance` override cannot be resolved reports `null` rather than a
confident `0` — the resolver validates against live state, so an
unresolvable override means "cannot say", not "owns nothing" (it is logged as
a warning server-side, renders as `—` on the page and `-` in the CLI).

### What did the sync actually look at?

A count of zero still leaves two very different explanations open: the
upstream really is empty, or its contents are invisible to the credentials
Agnes syncs with. Both read `ok · 0 models`. The second was observed live — a
Snowflake semantic view existed and the role the adapter connects as held no
privilege on it, so `SHOW SEMANTIC VIEWS` returned nothing — and it is a
misconfiguration an admin has to fix, not a state to accept.

The same four surfaces therefore also carry **`scan_scope`**: one line naming
what the source scans, derived from its own config at read time
(`src/semantic/scan_scope.py`), never stored — the scope is a property of the
row, not of a run. Per adapter:

| Source | `scan_scope` |
|---|---|
| Snowflake semantic views | `ESHOP_DEMO.RAW as ESHOP_DEMO_ROLE` — database, schema (or `ESHOP_DEMO (whole database)` when unscoped, plus `matching '<pattern>'` when a `like` narrows it) and the role that decides what is visible |
| Keboola Metastore | `Keboola project 4321 (Demo Project)` — the project the pinned connection is bound to |
| Databricks UC metric views | `Unity Catalog catalogs main, sales on <workspace host>` |
| git | `https://example.com/acme/semantics.git @ main matching '**/*.yaml'` — repository, ref (`default branch` when unset) and the glob, stated even when it is the default: a repo of `*.yml` documents against the default `*.yaml` pattern clones fine and matches nothing |
| upload / native | `uploaded documents (3)` |

`null` means no scope could be derived (an adapter with no resolver, or a
config too incomplete to name one) and every surface simply omits it — a new
adapter is additive here too. The string carries coordinates only: no token,
no credential env-var name, and any URL it echoes has its `user:pass@`
userinfo stripped first.

### Which sources the sweep runs

`enabled: false` (`--disabled` on `add`, or `PUT .../sources/{id}` with
`enabled: false`) excludes a source from **both** this scheduled sweep and the
manual `agnes admin semantic source sync <id>` / `POST .../sources/{id}/sync`
— a disabled source's manual sync now answers `409 source_disabled` instead of
running. Re-enable it (`enabled: true`) to bring it back into rotation for
both paths.

This is the path for `git`/`upload`/`connection` sources alike, and since
#1707 Block 3 it is the ONLY scheduled semantic refresh. The Keboola and
Databricks connectors used to run their own, longer-standing ones (`POST
/api/admin/run-keboola-semantic-layer-refresh` /
`.../run-databricks-semantic-layer-refresh`); both endpoints and both
scheduler entries are gone.

Their sync logic is not: the same adapters compose the same documents and the
same central projector writes them. Only the trigger moved, and an operator
has nothing to do — every sweep first registers the sources those triggers
implied (`src/semantic/legacy_migration.py`):

| Legacy trigger | Auto-registered as | Provenance of the rows it writes |
|---|---|---|
| Keboola Metastore refresh | one `connection` source per Keboola connection holding a master token (`keboola_<connection id>`), or one for the legacy `KEBOOLA_STACK_URL`/`KEBOOLA_STORAGE_TOKEN` pair when no connection has one | unchanged: `source='keboola_metastore'`, `source_ref=<connection id>` — carried by a `config.provenance` override |
| Databricks metric-view refresh | the workspace, when one is configured (`databricks_default`) | unchanged: `source='ossie_connection'`, `source_ref='databricks_default'` |

The provenance override is why an upgrade is a no-op for what is *stored*:
every semantic model, metric, glossary term and column description is owned
by its `(source, source_ref)` pair, and re-importing the same upstream under
a new label would orphan every existing row and write a duplicate beside it.
A migrated Keboola source also carries `config.safe_prune: true`, the
full-wipe guard that sync has always used — an upstream answering with
nothing usable must not delete an installation's whole metric registry.

Registration is idempotent and never a get-or-*replace*: a source an admin
renamed, re-scoped or disabled stays exactly as they left it.

**`config.provenance` is Agnes-managed and not admin-writable.** It names the
`(source, source_ref)` pair a source's rows are written *and pruned* under, so
a source allowed to claim an arbitrary one could delete another connection's
models, metrics, glossary terms and column descriptions. `POST`/`PUT
/api/admin/semantic-sources` refuse a config carrying it (`400
provenance_not_settable`), and a stored override is validated on every sync:
the label must be a migrated legacy one, the source must run that label's
adapter, and the `source_ref` must be the source's own connection (or, for the
legacy env-credential row, the pair that path has ever stamped).

Three things the sweep skips rather than syncs — two carried over from guards
the retired triggers had built in, one for a source that outlived the
connector it reads:

| Skip | When | Where it shows |
|---|---|---|
| `skipped_not_configured` | the connector behind a `connection`-kind source reports that it is not configured on this instance at all (its credentials/connection are gone), so importing would raise that connector's own "not configured" on every run, forever. The row is never deleted: skipping is reversible when the configuration returns. **Per-adapter opt-in** — the sweep asks the source's adapter through the optional `unconfigured_reason` hook, which `databricks_metric_views` and `snowflake_semantic` implement; an adapter without it is always "ready" and its failures stay failures (`keboola_metastore`, for instance, raises "re-point or delete this source" for a connection that is gone, which is a finding an admin must see, not a skip) | the sweep's response, plus `last_sync_status='skipped'` with the reason in `last_sync_error` on the row, and the "Sources that are not syncing (skipped)" section of the health report (`/admin/semantic-layer` Health tab, `agnes admin semantic health`) |
| `skipped_running` | a Keboola source whose rows the login-triggered sync (`run_semantic_layer_refresh_background`) is writing right now — the two share one single-flight guard, so they can never overlap | the sweep's response only; the row keeps its last real sync state and the next sweep picks it up |
| `skipped_duplicate_project` | a second source resolving to the SAME upstream Keboola project as one already imported this sweep (two connections may point at one project) — importing both would write one project's rows under two refs that then delete each other's | the sweep's response, plus `last_sync_status='skipped'` with the reason in `last_sync_error` on the row |

**`skipped_duplicate_project` is Keboola-specific, on purpose (P2-2 of the
post-#1707 remediation).** `duplicate_upstream_reason()`
(`src/semantic/legacy_migration.py`) only resolves upstream identity for the
`keboola_metastore` adapter (`sweep_project_identity()`); a manually-added
`connection`-kind source of a *different* adapter pointed at the same
upstream project has no equivalent check. This was a deliberate scope
decision, not an oversight: Databricks avoids the problem structurally (one
workspace resolves to a singleton `databricks_default` source, so there is
nothing to duplicate); `git`/`upload`/native sources have no "upstream
project identity" the same way a warehouse connection does, so a generic
identity resolver would have nothing to compare. The remaining risk is an
admin manually registering two Snowflake (or future-adapter) connections at
the same warehouse/database — a narrow operator-error window that requires
deliberate misconfiguration, not something a scheduled sweep can trigger on
its own — so it is accepted rather than built against. Revisit if a second
adapter after Keboola turns out to have the same "one credential, many
connections" shape that makes the duplicate real.

## Adapters — adding a source format

An adapter turns one source's payload into Ossie documents and does nothing
else. It never writes to the database; validation and persistence happen once,
centrally.

```python
class MyAdapter:
    def extract(self, config: dict) -> list[str]:
        """Return Ossie documents as text."""
```

Register it in `src/semantic/adapters/__init__.py`. That is the whole contract —
which is the point: a new format is one function, not a new write path.

An adapter backed by a **connector** may add one optional method, and should
when "this connector is not configured here" is a state an admin can reach:

```python
    def unconfigured_reason(self, config: dict) -> str | None:
        """Why this connector cannot be read on this instance right now."""
```

It answers only "is the connector configured at all" — never "is the upstream
reachable", which is a failure and belongs on the row. The scheduled sweep
asks it before importing and skips the source (`skipped_not_configured`)
instead of failing it on every run once an admin deconfigures the connector
under a source that already exists.

`databricks_metric_views` and `snowflake_semantic` implement it — both are
auto-registered (the Databricks sweep migration; the Snowflake opt-in in the
/admin/data-sources wizard), so both can outlive the connection they read.
An adapter that does not implement it is always "ready", which is the right
default: `keboola_metastore` answers a missing connection with an error
telling the admin to re-point or delete the source, and that is a finding to
surface, not a skip.

Return the document text **as produced**, never re-serialized through a YAML
dumper. Export hands that exact text back out, so a round-trip through
parse-and-dump would silently reorder keys and strip comments.

Five adapters ship today: `native` (the source already publishes Ossie),
`keboola_metastore` (composes a document from a Keboola project's metastore
objects), `snowflake_semantic` (composes one document per Snowflake semantic
view), `databricks_metric_views` (composes one document per Unity Catalog
metric view), and `powerbi_tmsl` (composes one Ossie 0.3.0 document from each
uploaded Power BI `model.bim`; see *Power BI models* below).

Every `connection`-kind adapter must also be named by its `source_type` in
`SEMANTIC_ADAPTER_BY_SOURCE_TYPE` (`src/semantic/coverage.py`) in the same
change. That map is what the cross-domain coverage report reads, and a source
type absent from it reports `not_applicable` — "no adapter exists for this" —
which is a lie the moment one does.

An adapter name that nothing is registered under is refused at registration
(`400`, naming the adapters that do exist) rather than at the first sync.

### `keboola_metastore`

A `connection`-kind source whose config carries only scope — never
credentials. Either `connection_id` (a registered Keboola connection; its
master (owner) Storage token is read from that connection's own vault slot)
or `legacy_credentials: true` (the `KEBOOLA_STACK_URL` /
`KEBOOLA_STORAGE_TOKEN` pair). Registering one by hand is rarely needed: the
scheduled sweep registers one per master-token connection automatically (see
*Scheduled refresh* above).

Before each fetch the adapter runs the two preflight checks this sync has
always run — the token must be a master token (the Metastore rejects anything
else with an opaque error) and it must open the project its connection is
bound to. Either failing records the error on the source row and imports
nothing, rather than filing another project's semantic layer under this
connection's provenance.

Every expression of a model is tagged with the model's `sql_dialect`
(`Snowflake` → `SNOWFLAKE`, `BigQuery` → `BIGQUERY`). A model without one
takes the dialect of its project's backend, `owner.defaultBackend` in the
`tokens/verify` response the sync's master-token preflight already fetches.
Metrics then go through the same DuckDB translation as `snowflake_semantic`
below: a metric that translates, passes the SQL gate and binds to a
registered table runs locally as DuckDB SQL, and any other metric is listed
with a "not locally runnable" note.

When neither the model nor the backend names a Snowflake or BigQuery dialect
(a missing backend, or Redshift, Synapse and other backends the pinned schema
has no value for), no metric is guessed into a warehouse dialect. A metric
whose SQL passes the SQL gate as DuckDB as-is is tagged `ANSI_SQL` and treated
like any portable metric. Every other metric stays out of the model's
`metrics`, is kept verbatim under the model's `unknown_dialect_metrics`
extension, and projects into the catalog with a "not locally runnable" note.

### `snowflake_semantic`

Register it as a `connection`-kind source; the config carries only scope, never
credentials — those resolve from the instance's Snowflake connection like every
other Snowflake code path:

```bash
agnes admin semantic source add --kind connection --name "Snowflake semantic views" \
    --adapter snowflake_semantic
```

Optional scope keys in `config`: `database` (defaults to the connection's),
`schema` (defaults to every schema in the database), `like` (a SHOW pattern).

It reads `SHOW SEMANTIC VIEWS` and `DESCRIBE SEMANTIC VIEW` through the DuckDB
Snowflake extension's `snowflake_query()` pass-through — those are DDL commands,
not table scans, so they cannot go through the ATTACHed catalog the rest of the
connector uses. Credential egress is gated by the same host allowlist and SECRET
as every other Snowflake path.

Logical tables become datasets, dimensions and facts become fields, metrics
become metrics, and relationships map `FOREIGN_KEY` → `REF_KEY`. The model name
is the fully qualified `DB.SCHEMA.VIEW`, because the importer keys storage on
the model name and two same-named views in different schemas would otherwise
overwrite each other.

`DESCRIBE SEMANTIC VIEW` also emits an `EXTENSION` row that the SQL reference
does not document (name `CA`, Cortex Analyst). It is the only place the declared
time dimensions and every relationship's `join_type` appear at all, so it is
parsed for those two and carried whole in the model's `custom_extensions`. A
malformed payload costs its annotations and nothing else.

**Every expression is tagged `SNOWFLAKE`.** `src/semantic/dialect.py` resolves
`ANSI_SQL` as the local dialect — the only one the pinned schema's `Dialect`
enum accepts today that is also locally runnable (a dormant `DUCKDB`
preference sits ahead of it in code for when the vendored schema grows that
value, but no document can declare it yet). A `SNOWFLAKE` or `BIGQUERY`
expression is translated to DuckDB with sqlglot; when the translation parses,
passes the SQL gate's function rules and binds to a registered table, the
projected metric's `sql` is the DuckDB version and its `notes` carry the
warehouse original. Anything else projects with a "not locally runnable" note
and is never spliced into a local DuckDB query. `get_semantic_context` adds a
`local_expression` (the DuckDB translation, or the reason there is none) to
every full metric whose expression is only in a warehouse dialect. Importing
gives you the catalog, the metric SQL, the lineage and Snowflake's own AI
instructions. Facts and
metrics marked `PRIVATE` upstream carry that label in `custom_extensions` rather
than being presented as ordinary public surface.

### `databricks_metric_views`

Composes one document per Unity Catalog **metric view** — Databricks's
semantic layer — discovered via `information_schema.tables`
(`table_type='METRIC_VIEW'`) per configured catalog, with each view's YAML
definition read through `SHOW CREATE TABLE`. As with `snowflake_semantic`,
the config carries only scope — never credentials, which resolve from the
instance's Databricks connection (`resolve_databricks_settings()`) like every
other Databricks code path, so a semantic source row never becomes a second
place a workspace token is stored. Register it the same way as the Snowflake
adapter:

```bash
agnes admin semantic source add --kind connection --name "Databricks semantics" \
    --adapter databricks_metric_views
```

The scheduled refresh (`POST /api/admin/run-semantic-sources-refresh`,
see [`DATA_SOURCES.md`](DATA_SOURCES.md#semantic-layer-sync-unity-catalog-metric-views))
registers this source automatically under a fixed id (`databricks_default`)
if a workspace is configured and it does not already exist — manual
registration through the CLI, or the connect wizard's "Also sync semantic
views" opt-in, is only needed to pin a specific `connection_id` or a second,
differently-scoped source (e.g. a narrower `config.catalogs`).

Optional scope keys in `config`: `catalogs` (a list; or the single `catalog`,
defaulting to the connection's own catalog / `semantic_layer_catalogs`) and
`connection_id`, which pins WHICH Databricks connection this source reads —
the connect wizard writes the row it just saved. A pinned connection that no
longer exists, or that turns out to belong to another connector, fails the
sync by name rather than falling back to the default — which would import a
different workspace's metric views under this source's provenance.

`dimensions[]` become dataset fields, `measures[]` become metrics, and there
is no analogue to Keboola's relationships, constraints or glossary because
the YAML declares none. **Every measure expression is tagged `DATABRICKS`** —
the full runnable `SELECT MEASURE(...) FROM <metric view>`, not a bare
fragment, since a metric view is a warehouse-side object with nothing in
`table_registry` to bind against; the measure's own `expr` fragment is not
runnable anywhere on its own and rides along instead in `custom_extensions`.
`MEASURE()` is a Databricks-only aggregate, so the same
`src/semantic/dialect.py` rule as Snowflake's applies: readable here, refused
for local DuckDB execution, runnable through `agnes query --remote`. The
model name is the fully qualified `catalog.schema.view`, for the same
name-collision reason as Snowflake's `DB.SCHEMA.VIEW`.

## Reserved model names

A model's slug is its name, and the model's page is `/semantic-layer/<slug>`.
A name equal to a fixed page under `/semantic-layer/` (today `new`, the page
for building a model) would make that page unreachable, so the set is derived
from the mounted page routes (`reserved_model_slugs` in
`src/semantic/importer.py`) and a new fixed page reserves its segment on its own.
`POST /api/semantic-models/apply` (and `agnes semantic-model apply`, the MCP
`apply_semantic_model` tool) and `POST /api/admin/semantic-models`
(`agnes admin semantic import`) refuse such a name with
`422 {"code": "slug_reserved"}`. A source sync stores it as `<name>-<stable id>`,
the same suffix it uses for two models sharing a name; a model the source
already stores under a reserved slug, or under the `<name>-<stable id>` it was
given, keeps that slug across syncs (an edited document keeps it when it is the
source's only model of that name), so its grants and Data Package links survive.

## Ownership: imported models are read-only

A model that came from a registered source cannot be edited through the API —
`PUT` returns `409 source_owned` and names where to change it instead. Edit it
at the source: a commit in the git repo, or upstream for a connection-backed
source. A model created directly through the admin API stays editable.

Removing a source keeps the models it imported. Nothing syncs them any more,
so the `409 source_owned` for such a model says its source no longer exists
and names detaching instead (`POST /api/admin/semantic-models/{model_id}/detach`
with `confirm_detach=true`, `agnes admin semantic detach`); once detached, it
can be edited or deleted like a manual model. The `409` detail carries
`source_removed: true` in that case. `POST /api/semantic-models/apply` (also
used by the web model builder and by non-admins) says an admin has to detach it
instead of naming the admin route. Detaching needs the Postgres app-state
backend; on a DuckDB-backed instance the message says so. The Databricks
source (`databricks_default`) is the exception while a workspace is configured:
the next scheduled sweep registers it again and re-syncs its models, so the
`409` keeps the usual "edit it there, then re-sync" message.

This is not bureaucracy. A scheduled sync prunes what upstream no longer has, so
an edit made downstream would be reverted on the next run — silently, and at an
unpredictable time.

**"The document is the owner" has three intentional exceptions (P2-3 of the
post-#1707 remediation).** Every connector-sourced writer (Keboola,
Snowflake, Databricks, native/manual) converged onto `project_document` —
metrics are a *projection* of a stored Ossie document, never written
directly. Three older, independent writers remain outside that model and
write straight to `metric_definitions`:

- `POST /api/admin/metrics` (generic REST create/update)
- `POST /api/admin/metrics/import` (YAML upload; stamps `web_upload`, or `yaml_import` with `mode=directory`)
- `agnes admin metrics import docs/metrics/` (the CLI "starter pack",
  through the API or, with `--scope local`, a direct repository write). It is
  upsert-only by default, so the registry grows but never shrinks. When the
  directory is the source of truth (a generated export), `--prune` also deletes
  the metrics this importer wrote earlier that the directory no longer
  contains. The scope is the writer, `source='yaml_import'`, narrowed by
  `--source-ref <label>` when several exports share one instance, so a metric
  authored in the UI or created by a connector is out of reach. Run
  `--dry-run` first: at the id level a rename is a delete plus a create.

These are accepted as permanent, intentional parallel paths, not a
migration backlog — a decision, not an oversight. A metrics-catalog-as-code
workflow (hand-authored YAML, or a REST call from an external tool) does
not need a full semantic document's datasets/relationships/constraints
machinery, and forcing one through that ceremony for a single ad-hoc metric
adds ritual without a corresponding benefit. They stay held together, as
they always have, purely by the `(source, source_ref)` convention every
writer — old and new — respects for pruning. Revisit only if one of these
three paths grows a real need for document-level features (relationships,
constraints, glossary) it currently has no way to declare.

## Provenance and pruning

Every projected row is stamped with the model's `source` and `source_ref`, and a
sync prunes only within its own `(source, source_ref)`. Two sources can never
delete each other's rows.

One documented exception: column descriptions prune at `(table_id, source)`
granularity, so two writers sharing a `source` value *and* describing the same
physical table prune each other's column descriptions. Metrics and glossary terms
are unaffected.

This is not hypothetical, and it does not need an exotic setup: `source` is the
source *kind*, not the source. Two registered semantic sources of the same kind
(both `ossie_git`) or two Keboola connections (both `keboola_metastore`) already
share one `source` value, so whichever syncs last wins for any table both
describe. `column_metadata.source_ref` exists on Postgres and the projector
records it; the prune does not read it yet, because the frozen DuckDB app-state
schema has no such column and cannot gain one — closing the gap means accepting
a per-backend difference in what a sync deletes, which is a decision, not a
detail.

## Semantic annotations: correcting a model a source owns

Sometimes a model a source owns is wrong or silent about something an admin has
verified: a column whose values need a caveat, a description that is out of
date. Editing it at the source is the real fix, but it can take a while, and
detaching the model gives up the sync. A **semantic annotation** fills the gap:
Agnes's own reviewed addition to, or correction of, one attribute of one object
in the model. The source's document is never edited. The annotation is kept
apart from it and merged into what every reader of the model receives, the
**effective document**.

Off by default. The `semantic_annotations` switch
(`semantic_layer.annotations_enabled` in `/admin/server-config`, no restart)
turns the reading side on, and the feature is Postgres-only. See
[`feature-flags.md`](feature-flags.md).

### Addresses and the two ops

An annotation targets one attribute through an address:

```
<model id>#<path>/<attribute>

git/repo-a/retail#model/description
git/repo-a/retail#dataset:orders/ai_context
git/repo-a/retail#dataset:orders/field:status/ai_context
git/repo-a/retail#metric:revenue/description
git/repo-a/retail#relationship:orders_customers/ai_context
git/repo-a/retail#glossary:churn/definition
```

Names are percent-encoded and matched case-insensitively; the stored address
uses the document's own spelling. A dataset, field, metric or the model takes
`description` or `ai_context`, a relationship only `ai_context`, a glossary
term only `definition`.

- `append_caveat` adds a line to an `ai_context`. Several caveats can stand on
  one attribute.
- `replace_text` replaces a `description`, a plain-text `ai_context` or a
  glossary `definition`. At most one is live per address.

The text may not state a count that goes stale ("12 datasets", "about 40
metrics"): the submission is refused with `volatile_count` and the phrases it
found.

### From finding to annotation

```bash
agnes admin semantic findings submit 'git/repo-a/retail#dataset:orders/field:status/ai_context' \
    --op append_caveat --text "'pending' also covers orders on hold." \
    --statement "Checked the order export: held orders are written as pending."
agnes admin memory proposals list --target semantic_model
agnes admin memory proposals show <proposal id>
agnes admin memory proposals approve <proposal id> --note "verified against the export"
```

A finding opens an improvement proposal in the memory review queue; nothing
reaches a reader until an admin approves it there, with a note saying how the
finding was verified. The approval may adjust the text (`--text`). An `update`
or `retire` finding (`--action`, `--annotation <id>`) replaces or ends an
existing annotation through the same review. Only admins submit and decide
semantic findings; memory curators do not see them, and no agent can file one.

`agnes admin semantic annotations list|show` lists what was approved, with the
source text each annotation was drafted against. `agnes semantic-model
annotations <slug>` shows any reader of the model the caveats and corrections
it currently carries.

### What readers get

Every reader of a model's content gets the effective document: the export,
search, `get_semantic_context` and `semantic_model_get`, validate-query, the
`agnes pull` cache, CLAUDE.md and the semantic-layer pages. A compact context
entry lists its caveats under `caveats`, and an object that carries an
annotation names it in an `AGNES` custom extension, so the origin is labelled.
The `content_hash` readers see is the effective one, so caches refresh when an
annotation changes. Projected metric and column descriptions
follow at the source's next sync. An annotation on a glossary term is never
projected into the flat glossary, which every signed-in user can read; it
reaches only the model's readers, through the effective document. While the
switch is off, readers get the stored document, exactly as before.

A detached model that still carries annotations is served by the export and
the MCP tools with the effective hash, so an apply or update round trip on it
must start from `agnes semantic-model export <slug> --layer source` (admin),
or it is refused with `409 stale_document`.

### Drift: the source always wins on change

A sync never deletes an annotation. Every sync reconciles the model's
annotations against the new document, whether the switch is on or not:

- the source's text under an annotation changed: it is **suspended** and no
  longer served, since it was written against text that is no longer there;
- the object or attribute is gone: it is **orphaned**;
- the whole model is missing from two syncs in a row: it is **orphaned**.

A suspended annotation can be re-stated against the new text with an `update`
finding, or ended with a `retire` one.

Design: [`superpowers/specs/2026-10-08-semantic-layer-edits-from-findings-design.md`](superpowers/specs/2026-10-08-semantic-layer-edits-from-findings-design.md).
HTTP reference: [`api-reference.md`](api-reference.md), *Semantic annotations*.

## Dataset links: when a dataset matches no table

A dataset is resolved to a registered table in this order: an admin-set link,
then an exact match of its `source` (or name) on the table id or name, then
`DATABASE.SCHEMA.TABLE` matched against the registered schema and table name.
A model imported from a BI tool often matches none of these: the tool's own
table name sits in `source`. The agent then cannot tell where the data
lives, the model's metrics do not bind and the table looks uncovered.

A **dataset link** closes the gap. It is kept in `semantic_dataset_links`,
keyed by the stored model id and the dataset name, apart from the document, so
a sync never touches it and a model a source owns can be linked without
detaching it. It can only point at a registered table.

```bash
agnes admin semantic link unmapped
agnes admin semantic link set git/repo-a/retail orders orders_fact
agnes admin semantic link list git/repo-a/retail
agnes admin semantic link clear git/repo-a/retail orders
```

Setting or clearing a link re-projects the model: its metrics bind to the
table and its column descriptions are stored under the table's id. A dataset
with neither a link nor a match is **unmapped** and carries a reason:
`no_source`, `not_db_schema_table`, `no_registered_table` or
`link_target_missing` (the linked table was deleted). A link whose dataset the
model no longer has is reported as `link_dataset_missing`. Unmapped datasets
are listed in the health report (`unmapped_datasets`), on the model's Datasets
tab and, as `resolved_table`, in `get_semantic_context` and the `agnes pull`
copy, where an unmapped dataset reads "unknown, do not guess".

Changing a link moves the model's column descriptions to the new table and removes them from the old one. A link whose dataset the model no longer has can still be cleared by the dataset name the health report shows. Turning the switch off stops serving link information at once; the metric and column projections made through links follow at the model's next projection.

Off by default (`semantic_dataset_links`, `semantic_layer.dataset_links_enabled`,
see [`feature-flags.md`](feature-flags.md)) and Postgres-only. Reference:
[`api-reference.md`](api-reference.md), *Semantic dataset links*. Automatic
mapping from Power Query partitions is a separate piece of work.

## Export

```bash
agnes semantic-model export retail > retail.yaml
```

Or over HTTP, gated on a grant for a Data Package the model is linked to (or a
direct grant on the model):

```
GET /api/semantic-models/retail.yaml
```

The bytes you get back are the bytes that were stored, unless approved
[semantic annotations](#semantic-annotations-correcting-a-model-a-source-owns)
apply to the model: then you get the effective document, re-serialized as
YAML. An admin can ask for the stored bytes with `--layer source`
(`?layer=source`).

## Reaching an agent: CLAUDE.md injection

An agent should learn a semantic model exists without being told to go
look — so every RBAC-filtered-readable ``status='valid'`` model gets a
one-line summary (slug, description, the author's own truncated
``ai_context.instructions``) injected into the agent's own ``CLAUDE.md``, on
every surface that spawns one:

- The workspace/chat sandbox's rendered CLAUDE.md (``src/claude_md.py::
  _semantic_layer_models``, via ``config/claude_md_template.txt``'s
  "## Semantic layer" section) — the default surface, always on.
- A named agent profile's persona prompt (``app/chat/agent_profile.py::
  _semantic_layer_section``) — condensed to the same minimal shape (no full
  metric/glossary dump), since a persona *replaces* the workspace CLAUDE.md
  rather than extending it. Covers web chat with a persona, Slack, `agnes
  chat`, and the one-shot agent API — every surface a named `agents` row can
  spawn from. This closed a real asymmetry (P1-3 of the post-#1707
  remediation): before it existed, a named agent got zero semantic context
  while a plain sandbox session always had it.

Not covered: a user's own local Claude Code session connected to Agnes only
as an MCP source (no Agnes-rendered CLAUDE.md exists there at all — that
project's CLAUDE.md is the user's own, unrelated to this instance). Such a
session can still reach the same information live via the
`get_semantic_context`/`semantic_model_search` MCP tools or the `agnes
semantic-model` CLI; it just never gets it injected ambiently.

## Reading the layer cheaply

How an agent reads the definitions decides whether the layer looks free or
expensive. The local cache above is the cheap path; when a read does go to
the server, batch it:

```bash
agnes semantic-model context dataset metric relationship     # whole layer, compact, ONE call
agnes semantic-model context metric --id net_revenue --id aov  # full detail, batched
agnes catalog --metrics --show revenue/net --show orders/aov   # repeatable too
```

`GET /api/semantic-models/context` has always accepted a LIST of selections;
both callers (the MCP tool and the CLI) used to hardcode a one-element list,
so a "what exists here?" bootstrap cost one round trip per type. This matters
more than the latency: every lookup leaves its payload in the agent's
conversation, and every later turn re-reads it. Forty lookups where five
would do is not forty round trips of waste — it is forty payloads multiplied
by the rest of the session. A definition already read this session is still
valid; re-fetching it buys nothing.

What that costs in tokens is measurable rather than arguable — see
[`observability.md`](observability.md) → *Chat cost*, which reports cached
and uncached tokens separately and prices each session by the model it
actually ran on. Charging a re-read of a cached prefix at the full input rate
(~10x its real price) is the single easiest way to make a governed layer look
expensive on paper.

## Encoding a rule so it cannot be missed

If a definition carries a business rule — "net revenue excludes cancelled
and returned orders" — put the rule in the document as a **constraint**, not
only in the metric's prose. A rule in prose is advisory: an agent that never
reads that field, or reads it and forgets, computes a confidently wrong
number. A `required_filter` constraint is checked by
`agnes semantic-model validate-query` *before* the query runs:

```yaml
custom_extensions:
  - vendor_name: AGNES
    data: >-
      {"constraints": [{"name": "net_revenue_excludes_cancelled",
       "constraint_type": "required_filter",
       "rule": "order_status NOT IN ('cancelled', 'returned')",
       "severity": "error", "metrics": ["net_revenue"]}]}
```

That is the difference between a layer that makes a mistake *cheap to catch*
(one lookup instead of a re-investigation) and one that stops the mistake.
Prefer the second wherever the rule can be written down. See *Query
validation* below for what the validator can and cannot check statically —
anything beyond a filter-presence check degrades to `post_execution_checks`,
which is honest rather than a guessed all-clear.

## Query validation

Before running a SQL statement, check it against the semantic layer: does it
trip a constraint, does it hit a metric declared only in another SQL dialect,
does it reference what you expect it to. (`src/semantic_validation.py` validates
a query against a document; `src/semantic/document_validation.py`, a different
module, validates a document against the Ossie schema.) The query validator is a
pure function over the document(s) — best-effort, case-insensitive text
matching against declared names, not SQL parsing — wrapped identically on
three surfaces:

```bash
POST /api/semantic-models/validate-query
agnes semantic-model validate-query "<SQL>" [--expect '[{"type":"metric","name":"mrr"}]'] [--target-engine duckdb] [--json]
validate_semantic_query   # MCP foundation tool
```

RBAC matches export/search — a Data Package grant or a direct grant on the
model, not admin-only — and every accessible `status='valid'` model is
consulted (a query may span more than one). An `error`-severity constraint
violation sets `valid: false`; a rule this module cannot check statically
(anything besides a `required_filter` presence check) degrades to
`post_execution_checks` rather than a guessed violation; a used metric whose
only declared expressions target another engine sets
`locally_executable: false` with a `mixed_dialect_warning`. With zero
accessible valid models the response is `{"available": false, "error":
"no_semantic_model", ...}` instead of the pure function's own empty-input
all-clear — do not read a missing `available` (or `available: true`) as
"no semantic layer configured".

Validation also happens **without being asked**. `POST /api/query` runs the
same check over the caller's readable models after a statement succeeds and
attaches `semantic_validation` to the response — but only when there is
something to say: an `error`-severity constraint violation, or a used metric
with no expression for the engine that actually ran the statement (DuckDB,
BigQuery, or a Databricks warehouse). A clean query, a caller who can read no
model, and an instance with no semantic layer all return `null`, so the field
appearing means something. Enforcement is **soft** by design — the rows are
untouched, the status stays `200`, and a failure of the check itself is
swallowed (logged, field omitted) rather than costing the caller their
result. `agnes query` prints each warning to stderr as `[semantic] …`, and the
MCP `query` tools (both transports) pass the field through — shortening, then
dropping, the advisory rather than letting it push a deliverable result over
the tool output cap, which raises rather than truncating. An advisory must
never fail a query.

Read it as a prompt to check, not as proof. Object detection is a
best-effort text match on declared names, not SQL parsing, so a column or
alias that happens to share a metric's name matches too; the payload says so
in `detection` and every warning line repeats it. Only the metrics that are
actually unexecutable are named (`not_executable_metrics`), never every
metric the statement mentioned. `post_execution_checks` — rules that cannot
be checked before running — ride along as **information**: this caller has
the rows but deliberately does not evaluate a business rule over them, and
they never raise the advisory on their own.

Constraints have no slot in core Ossie, so they ride `custom_extensions`
under the Agnes vendor name, and the key naming the rule kind is
`constraint_type` — the same key the Keboola adapter composes, the projector
copies into `metric_definitions.validation.rules[]`, and
`agnes catalog --metrics --show` renders:

```yaml
custom_extensions:
  - vendor_name: AGNES
    data: >-
      {"constraints": [{"name": "eu_only", "constraint_type": "required_filter",
       "rule": "region = 'EU'", "severity": "error", "metrics": ["revenue"]}]}
```

Not to be confused with `agnes semantic-model validate <file>` below,
which schema-checks a *document*, offline, before it is ever stored.

## Coverage: what each source still lacks

`GET /api/admin/semantic-model/coverage` (admin, `/admin/semantic-layer` →
**Coverage**) asks one question of **every** connected data source, not just
the ones with a semantic model: is there a semantic model, are there metrics,
glossary terms, a skill, a specialized agent, a knowledge base? Each answer is
`ok` / `partial` / `missing` / `not_applicable`. The report is computed by
`src/semantic/coverage.py::compute_cross_domain_coverage`.

Three things about it are deliberate:

- **`not_applicable` is not a gap.** Only four adapters exist (see *Adapters*
  above), so a BigQuery connection has no semantic-layer adapter at all.
  Reporting that as `missing`, next to a link into a create flow that does not
  exist for it, would invent work nobody can do.
- **Detail depth follows the connector, not the vendor.** Every cell has one
  `raw` slot in one place in the UI. Keboola's is fat because
  `connectors/keboola/semantic_layer.py::compute_semantic_coverage` computes a
  lot (token-identity mismatches, metrics blocked by their own definition,
  unregistered dataset tables); Snowflake's is thin because its adapter does
  not compute that yet. That report is a *provider* inside this one — it is
  neither replaced nor duplicated, and its own endpoint
  (`/api/admin/semantic-layer/coverage`) is unchanged.
- **Skills, agents and knowledge domains have to be told.** They live in their
  own registries with no notion of a data source, so the link is an explicit
  admin act — `resource_source_tags`, maintained via `… coverage tag/untag`.
  A tag must name a skill, agent or knowledge domain that exists
  (`404 unknown_resource` otherwise), and the report skips a tag whose resource
  was deleted after it was tagged.
  That table is **Postgres-only** (see `docs/migrations.md` → "Adding a PG-only
  feature"), so on the frozen DuckDB app-state backend these routes answer
  `501 requires_postgres_backend`.

## Auto-draft sweep: how coverage gaps get filled without a human starting it

Coverage (above) only *reports* a table with zero semantic-layer coverage; a
scheduled sweep (`POST /api/admin/semantic-auto-draft-sweep`,
`services/scheduler/__main__.py` fires it every 55 minutes; an admin can also
trigger it on demand) is what actually tries to close the gap, unattended.

A table with an access policy (`access_policy_sql`) is never drafted and is left
out of the drafter-access list: the drafting session reads sample values to
write a model every reader sees, so those values could be ones some people
cannot see. Model such a table by hand.

Each tick takes up to three uncovered, eligible tables and runs a headless
`semantic-model-builder` chat session per table
(`app.chat.headless.run_one_shot`), authenticated as the non-admin
**`semantic-drafter`** system identity (`app.auth.system_users`) — never an
admin, and never the caller who happened to trigger the tick. That identity
is what makes the rest of the design safe: every draft the session produces
lands in the `authoring_suggestions` moderation queue exactly like a
human-submitted proposal, **never applied directly**, no matter what the
session's own trigger prompt tells it to do (`src/semantic_autodraft.py`'s
`build_trigger_prompt` explicitly instructs the agent to call
`apply_semantic_model` itself, unattended — safe only because the caller's
own authority caps the outcome at "queued for review", not "live").

The same identity keeps those sessions out of the analyst-sessions store: the
chat-export bridge behind `/admin/sessions` (`app/chat/session_export.py`,
`sessions.include_chat`) refuses a session owned by a seeded system identity,
so the drafter's own modelling turns never appear as somebody's analysis,
never inflate the sessions KPIs or usage rollups. What an admin reviews is the filed
suggestion, not the transcript that produced it — see
[`docs/observability.md`](observability.md) → *Audit & activity trails*.

Dedup uses a `table_registry.semantic_draft_pending_at` stamp (**Postgres-only**
— see `docs/migrations.md` → "Adding a PG-only feature"; the sweep answers a
clean `501 requires_postgres_backend` on a DuckDB-backend instance before any
table scan or chat session runs), set BEFORE a table's session is invoked so
two overlapping ticks can never draft the same table twice. The stamp clears
the moment an admin resolves the resulting suggestion, approve or reject
alike — a rejected draft is eligible again immediately, on the theory that a
human just told the system something concrete about that table. Absent a
resolution, a stamp only goes stale after **7 days**, which is what actually
gives a table another try when its session filed nothing: a session that
merely timed out (60s, `_SWEEP_SESSION_TIMEOUT_S`) or genuinely finished
without calling `apply_semantic_model` both keep their stamp rather than
being retried on the very next tick, so a handful of tables the drafter keeps
declining can never occupy every batch forever. Never-stamped tables always
sort ahead of stale-stamped ones, so this retry stream can't starve a table
that has not been tried once.

The session is told it is fine — preferred, even — to submit a minimal,
explicitly-flagged-for-review model rather than invent structure the data
does not support, and to survey with `agnes schema`/`agnes describe` before
drafting anything. It is also pinned to a specific dataset-identity contract
(`dataset.source` must be the Agnes table id verbatim, never the upstream
native identifier) — without it, a drafted document would resolve to nothing
for both coverage credit and dedup-flag clearing, silently excluding the
table from every later sweep.

## Health: is the layer trustworthy right now

Coverage answers "what exists"; `GET /api/admin/semantic-layer/health`
(admin, `/admin/semantic-layer` → **Health**) answers "is what exists broken,
stale, or internally inconsistent" — a different question, in one response
(`src/semantic/coverage.py::compute_semantic_layer_health`):

- **`sources`** — every `semantic_sources` row's last sync outcome, verbatim,
  plus `owned_model_count` and `scan_scope` (see above): a source can sync
  `ok` and import nothing, and the status alone cannot say so — nor can the
  count say whether the upstream was empty or merely invisible. A dedicated
  **"Sources that synced but imported nothing"** section lists exactly those,
  naming what each one scanned, so a silently-empty source is an actionable
  finding rather than a number the reader has to notice — reported without
  error styling, because nothing failed.
- **`orphaned_models`** — non-`manual` models whose `source_ref` names no live
  source. Deleting a source (`DELETE /api/admin/semantic-sources/{id}`) does
  not cascade to the models it fed, so a project can vanish and leave its
  models silently pointing at nothing.
- **`orphaned_table_bindings`** — the same shape of gap, one hop over: a
  `metric_definitions` row bound by name (`table_name`/`tables[]`) or a
  `column_metadata` row bound by id (`table_id`) to a `table_registry` row
  that no longer exists — unregistering (or renaming) a table has no cascade
  either. Detection only (`src/semantic/orphans.py`); nothing here deletes
  the dangling metric/column rows, and a table delete is never blocked on it.
- **`invalid_models`** — documents with `status='invalid'`, and why.
- **Three static, document-only quality checks**, none of which touch live
  data: `metrics_missing_description` (a formula with no business decision
  written down — is "Revenue" gross or net?), `duplicate_metric_names` (the
  same name defined twice with a *different* formula — the "four sources of
  truth" anti-pattern), and `metrics_missing_relationships` (a metric whose
  SQL table-qualifies columns from two datasets with no declared relationship
  between them, read straight off the Ossie document — a substring heuristic
  over the expression text, advisory rather than authoritative, since exact
  parsing would need a grammar per dialect).
- **`coverage_summary`** — the missing/partial cell counts from Coverage,
  rolled up into two numbers.
- **`mutes`** — every currently active silence, so a finding already signed
  for by an admin is never reported as news a second time.

`semantic_health_mutes` is **Postgres-only**, and it is resolved *first* —
before any of the other, backend-agnostic checks run — so a DuckDB-backed
instance answers one clean `501 requires_postgres_backend` for the whole
report rather than a partial one that silently drops the one field muting
exists to keep visible.

**`orphaned_table_bindings` stays detection-only, forever, pending a real
product decision (P3-2 of the post-#1707 remediation).** There is no
"clean this up" action anywhere — no UI button, no CLI command, no API
endpoint — so an admin who sees the finding today resolves it by hand
(direct DB/API edits to the flagged `metric_definitions`/`column_metadata`
rows). This is confirmed as the CURRENT state, not endorsed as the RIGHT
one: whether semantic-layer hygiene should stay this hands-on, or whether
it deserves at least a guided cleanup command (e.g. `agnes admin semantic
health fix-orphan <id>` that deletes or re-points the specific flagged
row), is a genuine open product question with no recommendation attached
here — flag it in the next planning conversation rather than deciding it
silently in a documentation pass.

## Muting: turning a check off is a signature

An admin who has read a finding, decided it is expected and put the work in a
plan should be able to stop it shouting. What they must not be able to do is
make it vanish without a trace — a check that simply stops appearing leaves the
next reader unable to tell "fixed" from "hidden". So Agnes has no "dismiss"
button; it has a mute that carries **who**, **when** and **why**, and hands all
three back on every read (`/admin/semantic-layer` → **Mute**).

A mute names a scope, in one of three widths:

| Scope | Silences |
|---|---|
| `domain:<domain>` | that domain across every source |
| `source:<source_id>` | that source, every domain |
| `source:<source_id>:domain:<domain>` | one cell of the coverage grid |

`__local__` is a valid source id — it is the report's synthetic bucket for
registered tables with no connection. A scope that parses to neither form is
refused (`400 invalid_scope`) rather than stored: a row that looks like a mute
but matches nothing is worse than either outcome. So is a scope naming a domain
other than the six coverage domains (`400 unknown_domain`, listing them), a
scope naming a source that does not exist (`404`), and re-muting something already muted (`409`, with
the existing mute's id — read the reason somebody already gave before adding a
second one).

`expires_at` is the honest middle option: say when you expect to have fixed it
and let the check come back on its own. Omit it and the mute stands until
somebody unmutes it. Expired mutes drop out of the default list but stay
readable with `?include_expired=true` / `--include-expired` — the silence ends
at the expiry, the record of who chose it does not.

Muting is admin-only on every surface (UI, `agnes admin semantic
mute/unmute/mutes`, MCP `mute_semantic_check` / `unmute_semantic_check` /
`semantic_mutes_list`, REST), and both mutations are audit-logged.
`semantic_health_mutes` is **Postgres-only** (see `docs/migrations.md` →
"Adding a PG-only feature") — on the frozen DuckDB app-state backend every one
of these surfaces answers `501 requires_postgres_backend` rather than
pretending the check was silenced.

## Feedback: "that answer looked wrong"

Coverage says what is undocumented and health says what is broken. Neither can
see the third failure: the layer looked complete and the **answer** was still
wrong — a number nothing supports, a metric that means something other than its
name, a concept nobody defined. Only whoever read the answer knows that, so the
report channel is open to **any signed-in caller** (`POST
/api/semantic-feedback`), while the queue behind it is admin-only
(`/admin/semantic-layer` → **Feedback**).

Four surfaces file the same report, on purpose:

- **UI** — the Feedback tab lists the queue and resolves with a note.
- **Chat / agent** — the MCP tool `flag_semantic_issue`, whose contract is to
  *offer* filing when it cannot support its own answer and file only once the
  user agrees: reporting silently on someone's behalf and waiting for the user
  to remember are both wrong. (The matching workspace-prompt sentence ships
  with the agent-grounding rules.)
- **CLI** — `agnes semantic-model feedback submit` for anyone signed in;
  `agnes admin semantic feedback list/resolve` for the queue.
- **REST** — the endpoints above; the only surface that also accepts
  `model_content_hash`, which pins the report to the document version that
  produced the answer.

Resolving is a guarded transition: the second admin to close the same report
gets `409`, so the record of who fixed it and how is never overwritten.
`semantic_feedback` is **Postgres-only** (see `docs/migrations.md` → "Adding a
PG-only feature") — on the frozen DuckDB app-state backend every one of these
surfaces answers `501 requires_postgres_backend` rather than pretending the
report was filed.

## Approved metrics: owner, contract, definition hash

`metric_definitions` rows are regenerable projections, so a row alone cannot
carry a human's sign-off. Approval therefore binds to an explicit **contract**
(`src/semantic/metric_contract.py`) rather than to the row:

```json
{"table": "<registry table id>", "aggregate": "SUM(mrr_amount)",
 "required_predicates": ["status = 'active'"], "time_column": "billed_on",
 "timezone": "UTC", "dimensions": ["country"], "grains": ["day", "week", "month"]}
```

The contract is validated with sqlglot (DuckDB dialect) against an allowlist:
columns (plain identifiers, never qualified), literals, arithmetic,
CASE/COALESCE/NULLIF/CAST, comparisons, IN lists, BETWEEN, IS NULL, AND/OR/NOT,
and the top-level aggregates SUM, COUNT, COUNT(DISTINCT), AVG, MIN, MAX with no
nesting. Subqueries, window functions, other functions, `*` (except
`COUNT(*)`) and aggregate modifiers are refused. The stored contract is the
canonical text regenerated from the parsed expression, never the submitted
string. The compiler (`src/semantic/metric_compiler.py`,
`compile_metric_request`) builds SQL from the contract alone: the required
predicates are always applied, a request may only break down or filter by the
contract's dimensions and grains, every literal goes through one typed
serializer and every identifier through `quote_ident`. `last_days=N` means the
N complete days before `today` (half-open `[today-N, today)`); weeks start on
Monday.

`definition_hash` is a sha256 over a versioned canonical JSON of the metric's
meaning-bearing fields (id, source, source_ref, tables, expression, sql,
sql_variants, validation, filters, dimensions, time column, grain, type, unit)
plus the contract. Descriptions, display names, notes, synonyms and timestamps
are outside it. An approval row (`metric_approvals`) is immutable except for
revocation; a metric's state is `approved` when a non-revoked row's hash still
equals the hash recomputed from the live row and that row's contract,
`lapsed` when non-revoked rows exist but none match, and `none` otherwise.
The approval's `scope` is `contract`: it certifies the contract's calculation, which
is what verified numbers use, not the canonical `sql` text, and the contract
`aggregate` must equal the metric's own `expression`. Deleting a metric through the
admin API revokes its approvals and clears its owner; sync and projection prunes do
not, so a re-synced identical metric keeps its approval. `metric_owners` holds the owner; a metric without one cannot be approved.
`PUT /api/metric-approvals/{id}` accepts as `expected_definition_hash` either
the hash with the submitted contract or the metric-only hash from
`approval-preview`, so an approver can edit the prefilled contract.

Metric governance (approvals, owners, the Metrics catalog and verified numbers) sits behind the
`metric_governance` switch (`features.metric_governance_enabled`, off by default, read on every
call). Off, `/api/metric-approvals/*` and `/api/admin/metric-owners/*` answer
`404 feature_disabled`, metric responses carry no `approval` or `capabilities`, and the
`All metrics` tab of `/semantic-layer` is the list again instead of redirecting to `/metric-catalog`.

`metric_execution_policies` holds the owner's live execution policy for a metric
(`refresh_on_open`, `filterable_dimensions` and `reader_time_range`, all default off), set with `PUT /api/metric-approvals/{id}/policy`
by the owner or an admin with a person credential and audited as
`metric.policy_update`. It is deliberately outside the definition hash: changing
it never invalidates an approval or a verified number, and it is read live at
admission and again in the worker. It is shown as `refresh_on_open` in the
`approval` block (`metric_get`, the catalog) and set with `agnes admin metrics
policy <id> --refresh-on-open|--no-refresh-on-open --filterable-dimension <name> --reader-time-range`.
`filterable_dimensions` must be dimensions of the approved contract; it decides, with the
artifact entry's own `reader_filters`, which filters readers may apply to a report entry
(see `docs/artifacts.md`). Deleting the metric deletes its policy.

The tables are **Postgres-only**; on the DuckDB backend the write routes answer
`501 requires_postgres_backend` and the `approval` block of `GET
/api/metrics/{id}` reports `state: unavailable`. The owner or an admin may
approve; a restricted principal (an agent token) may not.

## Commands

Two groups, split by who may run them — not by which endpoint family they
happen to call.

**`agnes semantic-model` — anyone signed in.** RBAC is per model (a Data
Package grant or a direct model grant), so these show exactly what the caller
can already read.

```bash
agnes semantic-model search <term> [--limit N] [--json]   # find models you can read
agnes semantic-model show <slug> [--json]                 # provenance, status, content hash
agnes semantic-model export <slug> [-o FILE]              # the document readers get; --layer source: stored bytes (admin)
agnes semantic-model annotations <slug> [--json]          # caveats and corrections the model carries

agnes semantic-model validate <file>          # offline: no server, no token
agnes semantic-model validate-query "<SQL>"   # see "Query validation" above
agnes semantic-model apply <file> [--description ...] [--expect-hash <hash>]

agnes semantic-model context dataset|metric|relationship [--id ...] [--model ...]
agnes semantic-model schema dataset metric relationship

agnes semantic-model feedback submit "<question>" [--sql ...] [--metric ...] [--comment ...]
```

`validate` deliberately needs neither a server nor a token — someone fixing a
document should not need an instance to check their work. It is **not**
`validate-query`: `validate` checks whether a *document file* is well-formed;
`validate-query` checks whether a *SQL statement* obeys the models you can
read, and needs a server.

`apply` is the write path for everyone: an admin's document goes live, anyone
else's is queued for admin moderation (the command labels which happened).

**`agnes admin semantic` — admin only.** Everything that changes what the
layer is, or reports on how healthy it is.

```bash
agnes admin semantic list [<term>] [--limit N] [--json]   # every model, any status
agnes admin semantic show <id|slug> [--json]
agnes admin semantic import <file>
agnes admin semantic delete <id|slug> [--yes]
agnes admin semantic detach|reattach <id|slug> [--yes]
agnes admin semantic link-package|unlink-package <slug> <package-id>

agnes admin semantic source add --kind git|upload|connection --name "..." [...]
agnes admin semantic source list [--enabled-only] [--json]
agnes admin semantic source sync <id>
agnes admin semantic source preview <id> [--detail] [--json]   # upstream models, nothing imported
agnes admin semantic source update <id> [--name] [--only M]... [--all-models] [--exclude M]... [--restore M]...
    [--exclude-object M:KIND:NAME]... [--restore-object M:KIND:NAME]... [--interval HOURS] [--enable|--disable]
agnes admin semantic source rm <id> [--yes]     # unregisters the source; keeps its models

agnes admin semantic coverage [--source <id>] [--json]   # PER SOURCE × domain grid
agnes admin semantic coverage tag <type> <resource-id> <source-id>
agnes admin semantic coverage untag <tag-id>
agnes admin semantic coverage tables [--limit N] [--json]  # PER TABLE: no model at all
agnes admin semantic keboola-import [--json] [--limit N]   # PER KEBOOLA PROJECT: what would import

agnes admin semantic health [--json]
agnes admin semantic mute <scope> [--reason "..."] [--expires <ISO8601>]
agnes admin semantic unmute <mute-id>
agnes admin semantic mutes [--include-expired] [--json]

agnes admin semantic feedback list [--status open] [--json]
agnes admin semantic feedback resolve <id> [--note "..."]

agnes admin semantic findings submit <address> --statement "..." [--text ...] [--op ...] [--action ...]
agnes admin semantic annotations list [--model <id>] [--status ...] [--json]
agnes admin semantic annotations show <annotation-id> [--json]
```

The three reports are three different questions, which is why
`keboola-import` no longer calls itself coverage:

| Command | Question | Endpoint |
|---|---|---|
| `coverage` | Per SOURCE: which of six domains is still empty? | `/api/admin/semantic-model/coverage` |
| `coverage tables` | Per TABLE: which registered tables no valid model describes | `/api/admin/semantic-coverage` |
| `keboola-import` | Per KEBOOLA PROJECT: how much of its published layer *would* import | `/api/admin/semantic-layer/coverage` |

Business terms projected out of a document are read through the glossary
surface: `agnes glossary search <term>` / `agnes glossary show <id>`.

### The same actions from an agent (MCP)

Every command above that an agent could plausibly need is also an MCP
foundation tool (`app/api/mcp/foundation_tools.py`), on the HTTP transports
only — the stdio server carries no semantic tools by design. The tools are
thin wrappers over the same endpoints, so the admin gate, the validation and
the Postgres-only refusals stay in one place.

| MCP tool | CLI equivalent |
|---|---|
| `semantic_model_search` / `semantic_model_get` | `agnes semantic-model search` / `export` |
| `get_semantic_context` / `get_semantic_schema` | `agnes semantic-model context` / `schema` |
| `validate_semantic_query` | `agnes semantic-model validate-query` |
| `apply_semantic_model` | `agnes semantic-model apply` |
| `flag_semantic_issue` | `agnes semantic-model feedback submit` |
| `semantic_source_add` / `_list` / `_sync` / `_update` / `_preview` / `_remove` | `agnes admin semantic source add\|list\|sync\|update\|preview\|rm` |
| `semantic_model_detach` / `semantic_model_reattach` | `agnes admin semantic detach` / `reattach` |
| `semantic_model_link_package` / `_unlink_package` | `agnes admin semantic link-package` / `unlink-package` |
| `semantic_model_coverage[_tag/_untag]`, `admin_semantic_coverage`, `admin_semantic_layer_coverage` | `agnes admin semantic coverage*` / `keboola-import` |
| `semantic_layer_health`, `semantic_mutes_list`, `mute_semantic_check`, `unmute_semantic_check` | `agnes admin semantic health` / `mutes` / `mute` / `unmute` |
| `semantic_feedback_list` / `semantic_feedback_resolve` | `agnes admin semantic feedback list` / `resolve` |

Semantic findings and annotations have no MCP tool on purpose: an agent never
files and lands its own changes to what agents read, and agents already receive
approved annotations merged into `semantic_model_get` and `get_semantic_context`.

Two details worth knowing before an agent calls them:

- `semantic_model_detach` and `semantic_model_reattach` take their
  confirmation flag as a **required** argument, deliberately not defaulted to
  true. The caller has to decide, and an unconfirmed re-attach returns the
  staleness preview (when it was detached, whether the source has changed
  since) instead of acting. Both are Postgres-only and answer
  `501 requires_postgres_backend` on the frozen DuckDB app-state backend.
- Everything that writes is annotated non-read-only, so cloud chat's approval
  gate raises a card before it runs. Removing a source, detaching, re-attaching
  AND `semantic_source_sync` are additionally flagged destructive — a sync
  prunes, so an upstream that dropped a document takes the model and its
  package links with it, and no annotation should imply otherwise just because
  the action is routine.
- `semantic_source_add` cannot point the server at an arbitrary host with an
  arbitrary credential: see "What a git source is allowed to reach" above. The
  guardrail is in the transport, so it holds for the REST and CLI paths too.

### Renamed

Five groups that all read as "the semantic layer" became the two above. The
old spellings ran as hidden aliases for one release and have been removed, so a
script or note that still uses one fails with "No such command"; the new path
is in the right-hand column:

| Old | New |
|---|---|
| `agnes admin semantic-model <cmd>` | `agnes admin semantic <cmd>` |
| `agnes admin semantic-model export\|validate` | `agnes semantic-model export\|validate` |
| `agnes admin semantic-source <cmd>` | `agnes admin semantic source <cmd>` |
| `agnes admin semantic-layer coverage` | `agnes admin semantic keboola-import` |
| `agnes semantic-model coverage\|health\|mute\|mutes\|unmute` | `agnes admin semantic <same>` |
| `agnes semantic-model feedback list\|resolve` | `agnes admin semantic feedback list\|resolve` |

`agnes admin data-semantics` was removed outright with no alias — it scaffolded
a pre-Ossie workspace pack that nothing reads.
