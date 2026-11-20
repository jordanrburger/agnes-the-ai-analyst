# REVIEW.md

Review instructions for automated PR reviewers (Devin Review reads this file on
every pull request) and for humans. The project conventions live in
[`CLAUDE.md`](CLAUDE.md) and the change-safety sync-map in
[`CONTRIBUTING.md`](CONTRIBUTING.md); this file names the rules a review must
check on every diff and what counts as a violation.

Report every violation in sections 1-6 and 8-10 below as a **bug**, with the `file:line`
of the added line (for missing scenario evidence in section 6, cite the PR's validation section, and for section 9 its ticket section).
Each one blocks the merge. Section 7 is advice: post it as a
suggestion, never as a bug. For code findings, judge only lines the pull
request adds or changes — never flag code the diff does not touch.

## How to run a review: everything in the first pass

Every review run costs the author a push and a wait for the next run, so one
run reports everything it can find. A pull request should need one run with
findings and one clean confirming run, not a finding per run. This section is
for the automated PR reviewers (Devin Review, Copilot); the local
`/agnes-review` team keeps its own 15-finding report cap and counts what it
drops.

- **Read the whole pull request on every run**, against its base branch, not
  only the commits pushed since the previous run. A defect that was already
  there in an earlier run is reported now, once.
- **Report every finding in the run.** No cap on the count, no holding a
  lower-severity finding back for a later run, no stopping after the first
  serious one.
- **One finding per root cause, listing every occurrence.** Before posting a
  finding, sweep the whole diff for the same defect: the other branch of the
  condition, the other call sites, the error and cancellation paths, the
  DuckDB and Postgres sibling of a repository, the REST, CLI and MCP surfaces
  of one feature, the Jinja and React heads of one page, the docs and config
  that describe the behaviour. Name each occurrence with its `file:line` in
  that one finding. Code the diff does not touch may be named as an occurrence
  only when the change makes it inconsistent.
- **On a run after fixes, check each fix as new code.** For every finding of
  an earlier run that the author marked fixed, verify the fix covers every
  occurrence and that the lines it changed bring no new defect: a new error
  path, a race, a lost cancellation, a behaviour the other backend or surface
  does not share. An incomplete fix is one finding naming the sites still
  left.
- **Before finishing, walk the classes that otherwise surface late:**
  concurrency and interleaving (two writers, a lease lost mid-operation, a
  crash or cancellation between two writes, retries running twice); failure
  and refusal paths (what the caller sees, what is left half-written);
  authorization on every new route and surface; both app-state backends;
  every user-facing surface of the feature; docs, changelog and config that
  claim something the code no longer does.
- **Do not re-raise a finding the author answered with a reasoned verdict**
  unless a later change to the code that answer is about invalidates it, or
  you bring new evidence the answer missed.

## 1. No comments in code

**Rule.** Added or changed lines carry no comments. Code must explain itself
through names and structure; the why belongs in the PR description.
Full text: [`CONTRIBUTING.md` → "No comments in code"](CONTRIBUTING.md#no-comments-in-code).

**Flag:**

- a new comment line or trailing comment in any language — Python (`#`),
  TypeScript/JavaScript (`//`, `/* */`), shell, SQL (`--`), Dockerfile,
  workflow YAML, Terraform, HTML/Jinja (`<!-- -->`, `{# #}`), CSS — tests
  included;
- a new `TODO`, `FIXME`, `XXX` or `HACK` marker;
- commented-out code;
- a new docstring on a private helper, a module or a class that restates what
  the code says;
- an existing comment the diff extends or rewrites instead of deleting it.

**Do not flag:**

- a docstring the program consumes at runtime: a FastAPI route handler or
  Pydantic model (it becomes the OpenAPI description), an MCP tool function
  (its description for agents), a Typer or Click command (its `--help` text);
- tool directives: `# noqa: <code>`, `# type: ignore[<code>]`,
  `# pragma: no cover`, `# nosec`, `// eslint-disable-next-line <rule>`,
  `@ts-expect-error`, a shebang, an `SPDX-License-Identifier` header;
- `#`, `//` or `--` inside a string literal, URL or regular expression;
- Markdown files and other prose documentation.

## 2. On-prem parity — no unapproved cloud-provider dependency

**Rule.** The same code runs on the managed cloud fleet and on a customer's own
infrastructure with no cloud account. A new dependency on a cloud provider's
own service needs explicit approval, and the PR description must state how
on-prem gets the feature: the same code path through a portable seam (the
default), an on-prem alternative behind the same interface, or deliberately
unavailable on-prem with a clean failure.
Full text: [`CONTRIBUTING.md` → "Cloud-agnostic by default — on-prem parity"](CONTRIBUTING.md#cloud-agnostic-by-default--on-prem-parity).

**Flag** when the PR description does not name the approval and the on-prem
outcome:

- a new `google-cloud-*`, `google-api-python-client`, `boto3`/`botocore`,
  `azure-*` or other provider SDK in `pyproject.toml`, or a new import of one
  (`google.cloud`, `googleapiclient`, `boto3`, `azure.`) outside `connectors/`;
- a call to a provider's managed service from application code: Secret
  Manager, KMS, Cloud Storage/S3/Blob through a native client, Pub/Sub/SQS or
  another managed queue, Cloud Logging/Monitoring, Vertex AI or Bedrock as the
  only model path;
- the instance metadata server (`metadata.google.internal`, `169.254.169.254`)
  or a managed identity used for anything other than a data connector;
- code that branches on the hosting environment ("running on GCP", a project
  ID, a cloud-only environment variable) to decide whether a feature works;
- a feature marked unavailable on-prem that fails with an unhandled error
  instead of a clean, explained refusal, or that is missing from
  `docs/on-prem-deployment.md` Appendix B;
- a new outbound network destination missing from
  `docs/on-prem-deployment.md` Appendix A.

**Do not flag:**

- `src/object_store.py` (the S3-compatible object-store seam) and its callers;
- `connectors/llm/` (the provider-agnostic model client) and its providers;
- a data-source connector under `connectors/<name>/` (BigQuery, Snowflake,
  Databricks, Keboola, …) using that source's SDK — the customer chooses to
  connect it;
- Terraform under `infra/`, which is the managed-cloud deployment path.

## 3. Configuration values and secrets are runtime-resolved

**Rule.** A new setting is a key in `instance.yaml`, read with
`get_value("section", "key", default=...)` inside the function that uses it on
every call, and editable in `/admin/server-config` (declared in
`app/api/admin.py` `_KNOWN_FIELDS`). A new secret is a `system_secrets` vault
row named `<feature>/<name>`, read with `system_secrets_repo().get(...)` on
every call and set through a write-only admin endpoint (`require_admin`, value
never returned or audited). An admin changes either on a running instance with
no restart.
Full text: [`docs/CONFIGURATION.md` → "Adding a configuration value or secret"](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret).

**Flag:**

- a new `os.environ.get(...)`, `os.getenv(...)` or `os.environ[...]` read of a
  setting or secret in `app/`, `src/`, `services/` or `connectors/`, including
  the `os.environ.get(X) or get_value(...)` override pair;
- a new line in `config/.env.template`, a new Terraform variable,
  `runtime_secret_env` entry, GCP Secret Manager entry or fleet `tfvars` field
  that feeds an application setting;
- a secret stored in `instance.yaml`, a `${VAR}` reference, or a `*_env` field
  holding the name of an environment variable;
- a value read once — at import, into a module-level constant, in
  `create_app()`, or behind `lru_cache` — so changing it needs a restart;
- a new on/off/mode knob that is not a `Switch` in `app/switches.py`.

**Do not flag:** the tier-0 bootstrap values the store itself needs before it
can open — `DATA_DIR`, `STATE_DIR`, `CONFIG_DIR`, `DATABASE_URL`,
`AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`, `AGNES_ROLE`, `AGNES_WORKER_LANES`,
`AGNES_COORDINATION_BACKEND`, `AGNES_REDIS_URL`, `JWT_SECRET_KEY`,
`SESSION_SECRET`, `AGNES_BOOTSTRAP_TOKEN` — when the PR description says why a
new one cannot live in the store; an existing value keeping the sources it
already has; environment reads in `cli/` (the analyst's laptop) and `tests/`;
an input of the instance module's first-boot seed for a setting that already
exists, when it is written into the `instance.yaml` overlay only while that
file does not exist yet, adds no `.env` line, and its key is listed as
`first-boot-seed` in
[`docs/CONFIGURATION.md` → "Config ownership map"](docs/CONFIGURATION.md#config-ownership-map).
Such an input gives a new instance its day-1 value and nothing else: no later
apply can re-assert it, and the setting is changed afterwards the way it
always was. An input that is written on every boot, or that introduces a
setting, is still flagged.

## 4. Paved paths

Each need has one sanctioned way. Report an added line that uses the
**Never** column as a bug, even when existing code does the same — existing
code is not precedent
([`CONTRIBUTING.md` → "Existing code is not precedent"](CONTRIBUTING.md#existing-code-is-not-precedent)).

| Need | Use | Never |
|---|---|---|
| Read or write app-state | the `*_repo()` factory from `src/repositories/` | instantiating a repository class, raw `get_system_db()` |
| New app-state table or repository | `src/repositories/<name>_pg.py` registered `PG`-only + an Alembic revision + `src/db_pg.py` model | a DuckDB repository module, a `src/db.py` `_vN_to_v(N+1)` step |
| A Postgres-only feature on the DuckDB backend | raise `RequiresPostgresBackend` (a typed `501`) | an unhandled `500` |
| Gate an endpoint | a gate dependency from `app/auth/access.py` — `require_admin`, `require_admin_all_surface`, `require_resource_access(...)`, `require_collection_access(...)` — or an existing entity-authorizing dependency such as `require_session_principal` (`app/api/agent_sessions.py`) | a hand-written role or group check |
| Audit a surface | declare its posture in `src/audit_posture.py`; extra rows through `log_safe` (`src/audit_helpers.py`) with an action in `src/audit_events.py` `CATALOG` | `audit_repo().log()` outside the repository layer, an uncataloged action string |
| Put an identifier into SQL | `quote_ident` (`src/sql_ident.py`) | an f-string `f'"{name}"'` |
| Render markdown to HTML in the browser | `window.AgnesMarkdown.render` (`app/web/static/js/components/markdown_safe.js`) | `marked.parse` into `innerHTML`, a second sanitizer |
| Render an authored template | Jinja2 `SandboxedEnvironment` | a plain `Environment` |
| Client IP of a request | `trusted_client_ip` (`app/auth/client_ip.py`) | the leftmost `X-Forwarded-For` entry |
| Send a credential to an ATTACH host | `is_attach_host_allowed` (`src/orchestrator_security.py`) first | an unchecked host |
| Write a parquet something else reads | `atomic_publish`, or `claim_publish_temp` + `atomic_publish_finalize` (and `discard_publish_temp` on failure) for a staged write (`src/parquet_publish.py`) | `pq.write_table`, `to_parquet` or `COPY … TO` onto the destination path |
| Object storage | `object_store()` (`src/object_store.py`, S3-compatible) | a native GCS, AWS or Azure client |
| A setting | `get_value(...)` (`app/instance_config.py`) inside the function, declared in `app/api/admin.py` `_KNOWN_FIELDS` | `os.environ`, a module-level constant, an `lru_cache` |
| A secret | `system_secrets_repo().get("<feature>/<name>")` + a write-only admin endpoint | an environment variable, Secret Manager, `instance.yaml` |
| An on/off/mode knob | a `Switch` in `app/switches.py` `SWITCHES` | a `get_value`/environment pair |
| Staged enablement or an emergency off control for a feature | a `Switch` read with `switch_value` on every entry point: `purpose="rollout"` (`default=False`, `issue`, `introduced`) or `purpose="kill"` (default on) | a `get_value` pair, a rollout switch with no `issue`, a second switch for the same decision |
| An MCP tool | `app/api/mcp/foundation_tools.py` + `FOUNDATION_TOOL_NAMES` | a tool added to one transport module |
| A change to a page still on Jinja | extend `base_page.html` or `base_ds.html`, `--ds-*` tokens | `base.html`, a raw `#hex`, `var(--primary)`, a brand-new Jinja page (a new page is React, decision D1) |
| A React SPA page (`web/`) | a `web/src/patterns/` archetype with its slots filled from the catalogue (`web/src/patterns/README.md`); a list toolbar of view tabs, search, one Filter menu and one Display menu (D22), on an `IndexPage` that supplies the frame, table, group rows, quiet row actions, details panel and dialogs (D31); header actions as at most one `secondaryAction`, the `primaryAction` (one New menu when several things can be created), then the ⋯ `menu` | a one-off layout component next to the route, a `@keboola/design` import in a route file, a feature-built filter bar, table frame, details drawer, dialog chrome or name cell (D31), an `IndexPage` sections list for kinds that share columns, a `Modal`/`Sheet`/`AlertModal`/`FullScreenModal` import in a feature or route, a new `bespoke.json` route, a `Select` used as a list filter, stat cards or a segmented control that pick records, a sort `Select` or clickable column headers, an action in the toolbar, a row of more than two visible header buttons or the free-form header `actions` slot, a new page stylesheet (decision D17), a new global file under `app/web/static/css\|js/` |
| A card's corner, or a hover, selected, focus or disabled state (decision D21) | `--ds-radius-card` on every card (`--ds-radius-2xl` on a modal card); `--ds-state-hover` / `--ds-state-pressed`; `--ds-state-selected-*`; `--ds-focus-outline`; `--ds-disabled-opacity` | a literal or other radius step on a card; a hover painted with a fixed grey (`--ds-surface-dim`, `--ds-surface-sunken`, `--border-light`) or a hand-mixed wash; a neutral control that turns blue (`--ds-primary-light`, a `--ds-primary` mix) on hover |
| A button's style (decision D23) | `primary` for the one main action, `secondary` for every other visible action, `invisible` for quiet controls and for Cancel in a dialog or panel, `danger` for a button that deletes or revokes; on Jinja the same through `ds.button`, with `ghost` for Cancel | `variant="outline"`; a Cancel styled as `secondary` or `primary`; a second `primary` beside the main action; page CSS restyling `.btn-*` or a `Button` |
| A list, picker or other web UI surface a UX principle covers | the shared pattern, honouring every accepted principle in `.claude/rules/ux-principles.md` (entries in `docs/ux-principles/`) | an added list or picker that violates an accepted principle: a bug when its entry enforces it on that surface, advisory when the entry says `review only`. A diff that fixes a UX problem on one page that would plausibly recur elsewhere gets an advisory suggestion to register a principle, never a requirement |
| A CHANGELOG entry | a `changelog.d/<slug>.md` fragment | editing `CHANGELOG.md` |

## 5. The C4 model names every process, datastore and outside system

**Rule.** `docs/c4/` is the architecture model of Agnes: it names every
process, datastore and outside system Agnes runs or talks to. CI keeps the model
itself sound (`tests/test_c4_model.py`); whether it still matches the code is
this rule. Rules: [`docs/c4/README.md`](docs/c4/README.md).

**Flag:**

- a new process, sidecar or compose service with no container in
  `docs/c4/l2/containers.dsl`;
- a new datastore — a database, a bucket, a state directory on the data disk —
  with no container in `docs/c4/l2/containers.dsl`;
- a new outside system or outbound destination (a host, an SDK, a webhook
  target, an inbound caller) with no software system in
  `docs/c4/model/external-systems.dsl`.

**Do not flag:**

- a new file inside a capability the model already has a component for;
- a missing relationship between existing elements — the review team reports
  those, as advisory;
- `docs/c4/MODEL.md` and `docs/c4/DIAGRAMS.md`, which are generated.

## 6. Verified feature delivery and operational switches

**Rule.** A behavior change is verified on the integrated candidate before it
merges, and a verified feature ships enabled unless it needs a switch: a
rollout switch for staged enablement, a default-on kill switch for a rapid
shutdown independent of a deployment. A new outbound destination, a data
export, a paid external call and a surface reachable without sign-in always
have an operator off control. One task is one PR, review fixes included; a
second PR needs the first one deployed and verified. Full text:
[`CONTRIBUTING.md` → Dev workflow](CONTRIBUTING.md#dev-workflow) and
[When a feature needs a rollout switch](CONTRIBUTING.md#when-a-feature-needs-a-rollout-switch).

**Flag:**

- a behavior change whose validation section does not show the requested
  scenario run on this candidate: name the unverified behavior and cite the
  validation section. A faithful local run is enough; ask for a test
  deployment only for behavior that depends on the deployment environment;
- a change that sends instance data to a new outbound destination, exports
  data, adds a paid external call or opens a surface reachable without sign-in,
  and that an operator cannot turn off without a deployment: no kill or
  rollout switch on the path, and no configuration without which it does not
  run. The fleet telemetry export is exempt (`CONTRIBUTING.md` → *Telemetry
  export*);
- a change that needs staged enablement or rapid independent shutdown and whose
  control is missing or leaves an API, CLI, MCP, UI or background path
  reachable;
- a new rollout or kill switch with neither operational need, or a second
  control for surfaces governed by the same rollout decision;
- a new rollout switch that has no `issue` or no `introduced`, starts enabled,
  or lacks its registry, documentation or sweep entry.

**Do not flag:** missing scenario evidence on a change with no behavior to
observe (documentation, a refactor, CI or tooling, tests); a permanent
configuration switch for a durable per-instance setting, which section 4
covers; a PR that flips an existing switch to `default=True` or deletes a
switch past its window, which is the lifecycle working as designed.

## 7. Tests are the exception, not the default

**Rule.** A change is verified by running it. A new test is allowed as basic
coverage of a new or uncovered feature (its main use case, one refusal, one
boundary — a handful of tests), or for a bug actually found (one test), a
security or adversarial property, non-obvious logic running the product does
not exercise, a contract case for an existing frozen DuckDB↔PG pair, or a
whole-surface sweep that replaces many tests — and the PR description names
which.
Full text: [`CONTRIBUTING.md` → "Tests are the exception, not the default"](CONTRIBUTING.md#tests-are-the-exception-not-the-default).

**Flag:**

- a new test function or file whose PR description names no case, or one the
  test does not fit;
- more than a handful of new tests for one feature, or a test per line, field
  or variant;
- a new test of a banned kind, whatever it claims: an assertion on copy,
  markup, `id`/`class` or CSS; a read of template or JS source text; JS run
  under `node` from a source slice; a wall-clock timing assertion; a test of a
  hardcoded list or count; an existence-only test; a mock of the
  repository's own code; one test per field or variant; a docstring
  narrating the test's history;
- an unprotected test rewritten to pin a new incidental detail (copy, markup,
  a list, the shape of the implementation) — it should have been deleted;
- a second test added beside an existing one for the same use case;
- a raised count in `tests/test_value_ratchet_frozen.json` — the ratchet
  refuses new cases, and raising a count is how a PR would sneak one past it.

**Do not flag:** a missing test — never a finding, for any change, except the
contract case an existing frozen DuckDB-PG pair needs for a new method
(`CONTRIBUTING.md` sync-map); a deleted
test; a test updated because the expected outcome of its use case changed on
purpose; basic coverage of a new feature; a new case in an existing contract
or parametrized test that fits an exception; a `tests/remote` test for a confirmed RC finding; a detector test
for `scripts/verify_syncmap.py`.

## 8. Container images come from our private registries

**Rule.** Every image a component, instance, CI job, test harness or
development environment pulls comes from `agnes-upstream`, `agnes-releases` or
another private Keboola Artifact Registry repository, and a bumped version
becomes available there without a person copying it (preferred: the
keboola/agnes-fleet release and platform manifests). A public image is allowed
only on a branch before the merge; a manual copy needs the approval of the
person the author works for.
Full text: [`CONTRIBUTING.md` → "Container images come from our private registries"](CONTRIBUTING.md#container-images-come-from-our-private-registries),
details: [`docs/container-images.md`](docs/container-images.md).

**Flag** an added or changed line that:

- references an image on a public registry — `ghcr.io/...`, a bare Docker Hub
  name (`postgres:16-alpine`, `redis:7-alpine`) or `docker.io/...`, `gcr.io/...`,
  `quay.io/...`, a public ACR — in a compose file, a Terraform variable
  default, a startup or host script, a `FROM` line, a workflow, or code that
  pulls an image at runtime, including as a `${VAR:-default}` fallback;
- adds or bumps a private image reference without the pull request
  description naming the mechanism that makes that version available in the
  registry (a fleet manifest, the app build, or a copy workflow with a check);
- relies on a manual copy without the approval recorded in the pull request
  description and a row in the register in `docs/container-images.md`.

**Do not flag:**

- documentation that tells an on-prem customer how to point the image
  overrides at their own registry;
- a reference listed in `docs/container-images.md` → *References that still
  break the rule* that the diff does not touch.

## 9. An agent-created PR identifies its ticket or explains the exception

**Rule.** Before creating a PR, including a draft, an agent resolves its
ticket with the user when the task does not establish it. An agent-created
PR's `## Ticket` section contains the full Linear ticket link or, in place
of that link, `No ticket — <specific reason for the exception>`.
Full text: [PR ticket requirement](CONTRIBUTING.md#pr-ticket-requirement).

**Flag:**

- a missing or empty `Ticket` section, or one still containing template
  instructions;
- `N/A`, a bare "no ticket" or "hotfix" label, or a reason that only says
  no ticket exists instead of explaining why the PR must proceed without it;
- a ticket or exception reason present only elsewhere in the body, a
  comment, the branch name or the chat;
- a GitHub issue reference used in place of the required Linear link or
  exception reason.

Cite the PR body's `Ticket` section for these metadata findings. Judge the
explanation using the available task and PR context; do not invent urgency
or claim the agent skipped asking the user without evidence. An agent
opening a PR through a bot account still follows this rule.

## 10. No blocking work on the event loop

**Rule.** CPU-heavy or blocking work does not run on the asyncio event loop of a
process that serves HTTP or WebSocket traffic (`app`, `api`, `gateway`); it is offloaded to a worker thread (or a subprocess for
work that holds the GIL), and the PR description lists what moving it off the
loop changes.
Full text: [`CONTRIBUTING.md` → "Keep the event loop free"](CONTRIBUTING.md#keep-the-event-loop-free).

**Flag** an added or changed line that runs on the loop — in an `async def`
route, dependency, middleware, lifespan hook or background coroutine, without
an offload — and:

- waits synchronously, whatever the input size: calls DuckDB or Postgres (a
  repository method included: the Postgres engine is synchronous), makes an
  HTTP call through a synchronous client, waits on a subprocess, or acquires a
  `threading.Lock` other threads hold;
- builds or serializes a structure whose total size is not bounded small
  (`jsonable_encoder`, `json.dumps`, `model_dump`, the OpenAPI schema);
- reads or writes a file, or parses, compresses or hashes content that is not
  bounded small, a request body included (FastAPI decodes and validates body
  parameters on the loop even for a `def` handler);
- loops in Python where the total work has no small bound;

and also flag:

- an offload to a thread of pure-Python work that holds the GIL for long
  stretches (a long `re` match over input the caller controls, pack
  generation), which still starves the loop;
- an offload added without the PR description stating, for each guarantee the
  loop gave that applies (atomicity between awaits, ordering, lock scope, where
  a wait blocks, cancellation, context), how it holds after the move or what
  replaces it when it is lost;
- a `def` dependency that sets a `ContextVar` later code reads, or a sync
  `yield` dependency that acquires a thread-affine resource before `yield` and
  releases it after; a `def` WebSocket endpoint; a cheap handler that needs the
  running loop (`asyncio.create_task`, loop-local state) moved to `def`; a
  streamed response turned into a buffered one;
- a body parameter replaced by a raw `Request`, or a model return replaced by
  a returned `Response`, without the PR comparing the API contract before and
  after as CONTRIBUTING lists it (statuses and error envelopes, content types,
  refusal order, response validation and filtering, headers, cookies, bodyless
  statuses, the OpenAPI operation).

**Do not flag:**

- a docstring the program consumes at runtime: a FastAPI route handler or
  Pydantic model (it becomes the OpenAPI description), an MCP tool function
  (its description for agents), a Typer or Click command (its `--help` text);
- tool directives: `# noqa: <code>`, `# type: ignore[<code>]`,
  `# pragma: no cover`, `# nosec`, `// eslint-disable-next-line <rule>`,
  `@ts-expect-error`, a shebang, an `SPDX-License-Identifier` header;
- `#`, `//` or `--` inside a string literal, URL or regular expression;
- Markdown files and other prose documentation.

## 2. On-prem parity — no unapproved cloud-provider dependency

**Rule.** The same code runs on the managed cloud fleet and on a customer's own
infrastructure with no cloud account. A new dependency on a cloud provider's
own service needs explicit approval, and the PR description must state how
on-prem gets the feature: the same code path through a portable seam (the
default), an on-prem alternative behind the same interface, or deliberately
unavailable on-prem with a clean failure.
Full text: [`CONTRIBUTING.md` → "Cloud-agnostic by default — on-prem parity"](CONTRIBUTING.md#cloud-agnostic-by-default--on-prem-parity).

**Flag** when the PR description does not name the approval and the on-prem
outcome:

- a new `google-cloud-*`, `google-api-python-client`, `boto3`/`botocore`,
  `azure-*` or other provider SDK in `pyproject.toml`, or a new import of one
  (`google.cloud`, `googleapiclient`, `boto3`, `azure.`) outside `connectors/`;
- a call to a provider's managed service from application code: Secret
  Manager, KMS, Cloud Storage/S3/Blob through a native client, Pub/Sub/SQS or
  another managed queue, Cloud Logging/Monitoring, Vertex AI or Bedrock as the
  only model path;
- the instance metadata server (`metadata.google.internal`, `169.254.169.254`)
  or a managed identity used for anything other than a data connector;
- code that branches on the hosting environment ("running on GCP", a project
  ID, a cloud-only environment variable) to decide whether a feature works;
- a feature marked unavailable on-prem that fails with an unhandled error
  instead of a clean, explained refusal, or that is missing from
  `docs/on-prem-deployment.md` Appendix B;
- a new outbound network destination missing from
  `docs/on-prem-deployment.md` Appendix A.

**Do not flag:**

- `src/object_store.py` (the S3-compatible object-store seam) and its callers;
- `connectors/llm/` (the provider-agnostic model client) and its providers;
- a data-source connector under `connectors/<name>/` (BigQuery, Snowflake,
  Databricks, Keboola, …) using that source's SDK — the customer chooses to
  connect it;
- Terraform under `infra/`, which is the managed-cloud deployment path.

## 3. Configuration values and secrets are runtime-resolved

**Rule.** A new setting is a key in `instance.yaml`, read with
`get_value("section", "key", default=...)` inside the function that uses it on
every call, and editable in `/admin/server-config` (declared in
`app/api/admin.py` `_KNOWN_FIELDS`). A new secret is a `system_secrets` vault
row named `<feature>/<name>`, read with `system_secrets_repo().get(...)` on
every call and set through a write-only admin endpoint (`require_admin`, value
never returned or audited). An admin changes either on a running instance with
no restart.
Full text: [`docs/CONFIGURATION.md` → "Adding a configuration value or secret"](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret).

**Flag:**

- a new `os.environ.get(...)`, `os.getenv(...)` or `os.environ[...]` read of a
  setting or secret in `app/`, `src/`, `services/` or `connectors/`, including
  the `os.environ.get(X) or get_value(...)` override pair;
- a new line in `config/.env.template`, a new Terraform variable,
  `runtime_secret_env` entry, GCP Secret Manager entry or fleet `tfvars` field
  that feeds an application setting;
- a secret stored in `instance.yaml`, a `${VAR}` reference, or a `*_env` field
  holding the name of an environment variable;
- a value read once — at import, into a module-level constant, in
  `create_app()`, or behind `lru_cache` — so changing it needs a restart;
- a new on/off/mode knob that is not a `Switch` in `app/switches.py`.

**Do not flag:** the tier-0 bootstrap values the store itself needs before it
can open — `DATA_DIR`, `STATE_DIR`, `CONFIG_DIR`, `DATABASE_URL`,
`AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`, `AGNES_ROLE`, `AGNES_WORKER_LANES`,
`AGNES_COORDINATION_BACKEND`, `AGNES_REDIS_URL`, `JWT_SECRET_KEY`,
`SESSION_SECRET`, `AGNES_BOOTSTRAP_TOKEN` — when the PR description says why a
new one cannot live in the store; an existing value keeping the sources it
already has; environment reads in `cli/` (the analyst's laptop) and `tests/`;
an input of the instance module's first-boot seed for a setting that already
exists, when it is written into the `instance.yaml` overlay only while that
file does not exist yet, adds no `.env` line, and its key is listed as
`first-boot-seed` in
[`docs/CONFIGURATION.md` → "Config ownership map"](docs/CONFIGURATION.md#config-ownership-map).
Such an input gives a new instance its day-1 value and nothing else: no later
apply can re-assert it, and the setting is changed afterwards the way it
always was. An input that is written on every boot, or that introduces a
setting, is still flagged.

## 4. Paved paths

Each need has one sanctioned way. Report an added line that uses the
**Never** column as a bug, even when existing code does the same — existing
code is not precedent
([`CONTRIBUTING.md` → "Existing code is not precedent"](CONTRIBUTING.md#existing-code-is-not-precedent)).

| Need | Use | Never |
|---|---|---|
| Read or write app-state | the `*_repo()` factory from `src/repositories/` | instantiating a repository class, raw `get_system_db()` |
| New app-state table or repository | `src/repositories/<name>_pg.py` registered `PG`-only + an Alembic revision + `src/db_pg.py` model | a DuckDB repository module, a `src/db.py` `_vN_to_v(N+1)` step |
| A Postgres-only feature on the DuckDB backend | raise `RequiresPostgresBackend` (a typed `501`) | an unhandled `500` |
| Gate an endpoint | a gate dependency from `app/auth/access.py` — `require_admin`, `require_admin_all_surface`, `require_resource_access(...)`, `require_collection_access(...)` — or an existing entity-authorizing dependency such as `require_session_principal` (`app/api/agent_sessions.py`) | a hand-written role or group check |
| Audit a surface | declare its posture in `src/audit_posture.py`; extra rows through `log_safe` (`src/audit_helpers.py`) with an action in `src/audit_events.py` `CATALOG` | `audit_repo().log()` outside the repository layer, an uncataloged action string |
| Put an identifier into SQL | `quote_ident` (`src/sql_ident.py`) | an f-string `f'"{name}"'` |
| Render markdown to HTML in the browser | `window.AgnesMarkdown.render` (`app/web/static/js/components/markdown_safe.js`) | `marked.parse` into `innerHTML`, a second sanitizer |
| Render an authored template | Jinja2 `SandboxedEnvironment` | a plain `Environment` |
| Client IP of a request | `trusted_client_ip` (`app/auth/client_ip.py`) | the leftmost `X-Forwarded-For` entry |
| Send a credential to an ATTACH host | `is_attach_host_allowed` (`src/orchestrator_security.py`) first | an unchecked host |
| Write a parquet something else reads | `atomic_publish`, or `claim_publish_temp` + `atomic_publish_finalize` (and `discard_publish_temp` on failure) for a staged write (`src/parquet_publish.py`) | `pq.write_table`, `to_parquet` or `COPY … TO` onto the destination path |
| Object storage | `object_store()` (`src/object_store.py`, S3-compatible) | a native GCS, AWS or Azure client |
| A setting | `get_value(...)` (`app/instance_config.py`) inside the function, declared in `app/api/admin.py` `_KNOWN_FIELDS` | `os.environ`, a module-level constant, an `lru_cache` |
| A secret | `system_secrets_repo().get("<feature>/<name>")` + a write-only admin endpoint | an environment variable, Secret Manager, `instance.yaml` |
| An on/off/mode knob | a `Switch` in `app/switches.py` `SWITCHES` | a `get_value`/environment pair |
| Staged enablement or an emergency off control for a feature | a `Switch` read with `switch_value` on every entry point: `purpose="rollout"` (`default=False`, `issue`, `introduced`) or `purpose="kill"` (default on) | a `get_value` pair, a rollout switch with no `issue`, a second switch for the same decision |
| An MCP tool | `app/api/mcp/foundation_tools.py` + `FOUNDATION_TOOL_NAMES` | a tool added to one transport module |
| A change to a page still on Jinja | extend `base_page.html` or `base_ds.html`, `--ds-*` tokens | `base.html`, a raw `#hex`, `var(--primary)`, a brand-new Jinja page (a new page is React, decision D1) |
| A React SPA page (`web/`) | a `web/src/patterns/` archetype with its slots filled from the catalogue (`web/src/patterns/README.md`); a list toolbar of view tabs, search, one Filter menu and one Display menu (D22), on an `IndexPage` that supplies the frame, table, group rows, quiet row actions, details panel and dialogs (D31); header actions as at most one `secondaryAction`, the `primaryAction` (one New menu when several things can be created), then the ⋯ `menu` | a one-off layout component next to the route, a `@keboola/design` import in a route file, a feature-built filter bar, table frame, details drawer, dialog chrome or name cell (D31), an `IndexPage` sections list for kinds that share columns, a `Modal`/`Sheet`/`AlertModal`/`FullScreenModal` import in a feature or route, a new `bespoke.json` route, a `Select` used as a list filter, stat cards or a segmented control that pick records, a sort `Select` or clickable column headers, an action in the toolbar, a row of more than two visible header buttons or the free-form header `actions` slot, a new page stylesheet (decision D17), a new global file under `app/web/static/css\|js/` |
| A card's corner, or a hover, selected, focus or disabled state (decision D21) | `--ds-radius-card` on every card (`--ds-radius-2xl` on a modal card); `--ds-state-hover` / `--ds-state-pressed`; `--ds-state-selected-*`; `--ds-focus-outline`; `--ds-disabled-opacity` | a literal or other radius step on a card; a hover painted with a fixed grey (`--ds-surface-dim`, `--ds-surface-sunken`, `--border-light`) or a hand-mixed wash; a neutral control that turns blue (`--ds-primary-light`, a `--ds-primary` mix) on hover |
| A button's style (decision D23) | `primary` for the one main action, `secondary` for every other visible action, `invisible` for quiet controls and for Cancel in a dialog or panel, `danger` for a button that deletes or revokes; on Jinja the same through `ds.button`, with `ghost` for Cancel | `variant="outline"`; a Cancel styled as `secondary` or `primary`; a second `primary` beside the main action; page CSS restyling `.btn-*` or a `Button` |
| A list, picker or other web UI surface a UX principle covers | the shared pattern, honouring every accepted principle in `.claude/rules/ux-principles.md` (entries in `docs/ux-principles/`) | an added list or picker that violates an accepted principle: a bug when its entry enforces it on that surface, advisory when the entry says `review only`. A diff that fixes a UX problem on one page that would plausibly recur elsewhere gets an advisory suggestion to register a principle, never a requirement |
| A CHANGELOG entry | a `changelog.d/<slug>.md` fragment | editing `CHANGELOG.md` |

## 5. The C4 model names every process, datastore and outside system

**Rule.** `docs/c4/` is the architecture model of Agnes: it names every
process, datastore and outside system Agnes runs or talks to. CI keeps the model
itself sound (`tests/test_c4_model.py`); whether it still matches the code is
this rule. Rules: [`docs/c4/README.md`](docs/c4/README.md).

**Flag:**

- a new process, sidecar or compose service with no container in
  `docs/c4/l2/containers.dsl`;
- a new datastore — a database, a bucket, a state directory on the data disk —
  with no container in `docs/c4/l2/containers.dsl`;
- a new outside system or outbound destination (a host, an SDK, a webhook
  target, an inbound caller) with no software system in
  `docs/c4/model/external-systems.dsl`.

**Do not flag:**

- a new file inside a capability the model already has a component for;
- a missing relationship between existing elements — the review team reports
  those, as advisory;
- `docs/c4/MODEL.md` and `docs/c4/DIAGRAMS.md`, which are generated.

## 6. Verified feature delivery and operational switches

**Rule.** A behavior change is verified on the integrated candidate before it
merges, and a verified feature ships enabled unless it needs a switch: a
rollout switch for staged enablement, a default-on kill switch for a rapid
shutdown independent of a deployment. A new outbound destination, a data
export, a paid external call and a surface reachable without sign-in always
have an operator off control. One task is one PR, review fixes included; a
second PR needs the first one deployed and verified. Full text:
[`CONTRIBUTING.md` → Dev workflow](CONTRIBUTING.md#dev-workflow) and
[When a feature needs a rollout switch](CONTRIBUTING.md#when-a-feature-needs-a-rollout-switch).

**Flag:**

- a behavior change whose validation section does not show the requested
  scenario run on this candidate: name the unverified behavior and cite the
  validation section. A faithful local run is enough; ask for a test
  deployment only for behavior that depends on the deployment environment;
- a change that sends instance data to a new outbound destination, exports
  data, adds a paid external call or opens a surface reachable without sign-in,
  and that an operator cannot turn off without a deployment: no kill or
  rollout switch on the path, and no configuration without which it does not
  run. The fleet telemetry export is exempt (`CONTRIBUTING.md` → *Telemetry
  export*);
- a change that needs staged enablement or rapid independent shutdown and whose
  control is missing or leaves an API, CLI, MCP, UI or background path
  reachable;
- a new rollout or kill switch with neither operational need, or a second
  control for surfaces governed by the same rollout decision;
- a new rollout switch that has no `issue` or no `introduced`, starts enabled,
  or lacks its registry, documentation or sweep entry.

**Do not flag:** missing scenario evidence on a change with no behavior to
observe (documentation, a refactor, CI or tooling, tests); a permanent
configuration switch for a durable per-instance setting, which section 4
covers; a PR that flips an existing switch to `default=True` or deletes a
switch past its window, which is the lifecycle working as designed.

## 7. Tests are the exception, not the default

**Rule.** A change is verified by running it. A new test is allowed as basic
coverage of a new or uncovered feature (its main use case, one refusal, one
boundary — a handful of tests), or for a bug actually found (one test), a
security or adversarial property, non-obvious logic running the product does
not exercise, a contract case for an existing frozen DuckDB↔PG pair, or a
whole-surface sweep that replaces many tests — and the PR description names
which.
Full text: [`CONTRIBUTING.md` → "Tests are the exception, not the default"](CONTRIBUTING.md#tests-are-the-exception-not-the-default).

**Flag:**

- a new test function or file whose PR description names no case, or one the
  test does not fit;
- more than a handful of new tests for one feature, or a test per line, field
  or variant;
- a new test of a banned kind, whatever it claims: an assertion on copy,
  markup, `id`/`class` or CSS; a read of template or JS source text; JS run
  under `node` from a source slice; a wall-clock timing assertion; a test of a
  hardcoded list or count; an existence-only test; a mock of the
  repository's own code; one test per field or variant; a docstring
  narrating the test's history;
- an unprotected test rewritten to pin a new incidental detail (copy, markup,
  a list, the shape of the implementation) — it should have been deleted;
- a second test added beside an existing one for the same use case;
- a raised count in `tests/test_value_ratchet_frozen.json` — the ratchet
  refuses new cases, and raising a count is how a PR would sneak one past it.

**Do not flag:** a missing test — never a finding, for any change, except the
contract case an existing frozen DuckDB-PG pair needs for a new method
(`CONTRIBUTING.md` sync-map); a deleted
test; a test updated because the expected outcome of its use case changed on
purpose; basic coverage of a new feature; a new case in an existing contract
or parametrized test that fits an exception; a `tests/remote` test for a confirmed RC finding; a detector test
for `scripts/verify_syncmap.py`.

## 8. Container images come from our private registries

**Rule.** Every image a component, instance, CI job, test harness or
development environment pulls comes from `agnes-upstream`, `agnes-releases` or
another private Keboola Artifact Registry repository, and a bumped version
becomes available there without a person copying it (preferred: the
keboola/agnes-fleet release and platform manifests). A public image is allowed
only on a branch before the merge; a manual copy needs the approval of the
person the author works for.
Full text: [`CONTRIBUTING.md` → "Container images come from our private registries"](CONTRIBUTING.md#container-images-come-from-our-private-registries),
details: [`docs/container-images.md`](docs/container-images.md).

**Flag** an added or changed line that:

- references an image on a public registry — `ghcr.io/...`, a bare Docker Hub
  name (`postgres:16-alpine`, `redis:7-alpine`) or `docker.io/...`, `gcr.io/...`,
  `quay.io/...`, a public ACR — in a compose file, a Terraform variable
  default, a startup or host script, a `FROM` line, a workflow, or code that
  pulls an image at runtime, including as a `${VAR:-default}` fallback;
- adds or bumps a private image reference without the pull request
  description naming the mechanism that makes that version available in the
  registry (a fleet manifest, the app build, or a copy workflow with a check);
- relies on a manual copy without the approval recorded in the pull request
  description and a row in the register in `docs/container-images.md`.

**Do not flag:**

- documentation that tells an on-prem customer how to point the image
  overrides at their own registry;
- a reference listed in `docs/container-images.md` → *References that still
  break the rule* that the diff does not touch.

## 9. An agent-created PR identifies its ticket or explains the exception

**Rule.** Before creating a PR, including a draft, an agent resolves its
ticket with the user when the task does not establish it. An agent-created
PR's `## Ticket` section contains the full Linear ticket link or, in place
of that link, `No ticket — <specific reason for the exception>`.
Full text: [PR ticket requirement](CONTRIBUTING.md#pr-ticket-requirement).

**Flag:**

- a missing or empty `Ticket` section, or one still containing template
  instructions;
- `N/A`, a bare "no ticket" or "hotfix" label, or a reason that only says
  no ticket exists instead of explaining why the PR must proceed without it;
- a ticket or exception reason present only elsewhere in the body, a
  comment, the branch name or the chat;
- a GitHub issue reference used in place of the required Linear link or
  exception reason.

Cite the PR body's `Ticket` section for these metadata findings. Judge the
explanation using the available task and PR context; do not invent urgency
or claim the agent skipped asking the user without evidence. An agent
opening a PR through a bot account still follows this rule.

## 10. No blocking work on the event loop

**Rule.** CPU-heavy or blocking work does not run on the asyncio event loop of a
process that serves HTTP or WebSocket traffic (`app`, `api`, `gateway`); it is offloaded to a worker thread (or a subprocess for
work that holds the GIL), and the PR description lists what moving it off the
loop changes.
Full text: [`CONTRIBUTING.md` → "Keep the event loop free"](CONTRIBUTING.md#keep-the-event-loop-free).

**Flag** an added or changed line that runs on the loop — in an `async def`
route, dependency, middleware, lifespan hook or background coroutine, without
an offload — and:

- waits synchronously, whatever the input size: calls DuckDB or Postgres (a
  repository method included: the Postgres engine is synchronous), makes an
  HTTP call through a synchronous client, waits on a subprocess, or acquires a
  `threading.Lock` other threads hold;
- builds or serializes a structure whose total size is not bounded small
  (`jsonable_encoder`, `json.dumps`, `model_dump`, the OpenAPI schema);
- reads or writes a file, or parses, compresses or hashes content that is not
  bounded small, a request body included (FastAPI decodes and validates body
  parameters on the loop even for a `def` handler);
- loops in Python where the total work has no small bound;

and also flag:

- an offload to a thread of pure-Python work that holds the GIL for long
  stretches (a long `re` match over input the caller controls, pack
  generation), which still starves the loop;
- an offload added without the PR description stating, for each guarantee the
  loop gave that applies (atomicity between awaits, ordering, lock scope, where
  a wait blocks, cancellation, context), how it holds after the move or what
  replaces it when it is lost;
- a `def` dependency that sets a `ContextVar` later code reads, or a sync
  `yield` dependency that acquires a thread-affine resource before `yield` and
  releases it after; a `def` WebSocket endpoint; large pre-encoded content
  returned through a path that encodes it again or changes its wire form
  (bare `bytes` on the default JSON response); a returned `Response` that
  drops the route's `response_model` validation or filtering, status code,
  media type, headers or cookies, or sends a body with a status that allows
  none (`1xx`, `204`, `205`, `304`); a streamed response turned into a
  buffered one; a body parameter replaced by a raw `Request` without keeping
  the operation's `requestBody`, `422` and accepted content types; a returned
  `Response` that drops the operation's published success schema; a cheap
  handler that needs the running loop (`asyncio.create_task`, loop-local
  state) moved to `def`.

**Do not flag:** cheap in-memory work whose total cost is bounded small
(formatting a short string, a small dict already in memory, a page whose item
count and per-item size are both capped small); a synchronous wait or other
blocking call in the body of a plain `def` HTTP route or dependency, which
FastAPI already runs in the threadpool (the GIL, context, response and on-loop
serialization checks above still apply there); code that runs outside the
`app`, `api` and `gateway` processes (CLI, scheduler, worker jobs, connectors,
scripts); a line the diff does not add or change.
