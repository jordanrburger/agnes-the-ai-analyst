# Contributing to Agnes

This file is the single source of truth for change-safety invariants. The
`/agnes-review` review team walks the sync-map below; human contributors should
too. Full design: `docs/superpowers/specs/2026-06-05-agnes-dev-agent-kit-design.md`
(agents: `docs/superpowers/specs/2026-05-15-agnes-agents-design.md`).

## Dev workflow

1. Deliver one task in one PR per repository. Use local branches, worktrees
   and commits to build independent parts. Integrate them on the task branch.
   Split delivery only when the next step depends on deploying and verifying
   the preceding step. Name the deployed behavior and the observation that
   must succeed before the next step can proceed. The other reason is size:
   [a diff Devin cannot review](#keep-a-pr-small-enough-for-devin).
2. For a behavior change, verify the requested scenario through its real entry
   point on the integrated candidate. Run it locally if the environment
   faithfully exercises the behavior. Behavior that depends on the deployment
   environment is verified on a test deployment: an instance whose operator has
   agreed that it follows the branch image `:dev-<branch-slug>`, which
   `release.yml` builds on every push that changes code
   ([`docs/RELEASING.md`](docs/RELEASING.md#releaseyml--auto-build-on-every-push)),
   never an instance a customer or another branch is using. With no such
   instance, ask the person you work for before marking the PR ready. Record the
   revision, environment, action and observed result in the PR. Fix failures in
   the same PR and repeat the affected scenario; a later commit that changes
   behavior, a review fix included, repeats it too. A change with no behavior to
   observe (documentation, a refactor, tooling) needs no scenario. A new test is written only under an exception in
   `CONTRIBUTING.md` → *Tests are the exception, not the default*, named in the PR
   description.
3. Keep customer-specific content out of what ships. The repository is private,
   so docs, PRs and commits may reference internal repositories and Linear
   issues — but the Docker image built from it runs on every customer's
   instance, so code, comments, config defaults, templates and root files
   (including `changelog.d/` fragments) must not name a customer, project ID,
   internal hostname, service-account email, instance slug or secret. See
   [Shipped content](#shipped-content).
4. Before pushing, run the smoke lane: `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q` (one to two minutes; `--lane impacted` or the test files you changed by path when you want more). CI runs the smoke set plus the impacted tests on the PR and the full suite in the merge queue; a broad local run stops before collection unless you pass `--broad-local` (see [Test lanes](#test-lanes--what-to-run-locally-and-what-ci-runs) below).
5. Add a CHANGELOG fragment (`changelog.d/<slug>.md`, see `changelog.d/README.md`) for any user-visible behavior change. A feature/fix PR never edits `CHANGELOG.md` itself — only the release-cut PR does, when it folds the fragments in.

### Parallel worktrees

For a second, parallel session, create the worktree with
`scripts/dev/worktree-spawn.sh <branch> [base]`. It creates
`.worktrees/<branch-slug>` off the base (default: the current `HEAD`),
symlinks `user/`, `.env` and `data/` back to the main checkout, so the worktree
shares the local state, and gives it its own `.venv` synced from `uv.lock`.
A shared venv has one editable install for every worktree, so a `uv sync` in
one of them would make the others import its source.

- DuckDB-backed local state has one writer at a time: do not run `agnes pull`,
  `agnes push`, migrations or other DuckDB-writing commands concurrently
  across worktrees.
- The git stash stack is shared by every worktree of a checkout and by any
  other session using it, so set work aside with a WIP commit or a detached
  worktree at `origin/main`, not a bare `git stash`.
- For parallel Docker Compose stacks, set a unique project name first:
  `export COMPOSE_PROJECT_NAME=agnes-<branch-slug>`.
- When the work is merged, remove the worktree (`git worktree remove
  .worktrees/<branch-slug>`) and delete the branch (`git branch -d <branch>`).

Worktrees other tools create (Claude Code's `.claude/worktrees/<name>`, T3
Code, Codex) get the same setup: a `SessionStart` hook in
`.claude/settings.json` and `.codex/hooks.json` runs
`scripts/dev/worktree-link-shared.sh` on every session start (a no-op in the
main checkout). The script is idempotent, links only what the worktree lacks
and the main checkout has, and never replaces a real directory or file. It
replaces a `.venv` that is a link to the main checkout's venv, the setup older
worktrees got, with the worktree's own, so the first session start there takes
a few seconds longer. Run it by hand to repair an older worktree:
`scripts/dev/worktree-link-shared.sh <worktree-dir>`. A worktree that already
holds a stub `.venv` (left by an earlier `uv run`, no `bin/` inside) is left
alone: `rm -rf .venv` in that worktree first. The links point at the same
single-writer state as the main checkout, so the rules above apply to these
worktrees too. Without `uv`, create the venv with the install line in
[Dependencies](#dependencies--uvlock-is-what-ships).

## Shipped content

The repository is private, so docs, PRs, commits and planning material may
name Keboola's own private repositories (`keboola/agnes-fleet`, the infra
repos) and Linear issues. What ships is different: the Docker image is built
from this repository and runs on every customer's instance, and the code is
licensed source-available (PolyForm Small Business).

Shipped content is whatever the effective `.dockerignore` keeps, including its
`!` negations, plus what the CLI wheel built in the image includes; treat
`.dockerignore` as the source of truth. That covers code, comments, config
defaults, templates and root files such as `README.md`, `CLAUDE.md` and
`CHANGELOG.md` (and therefore every `changelog.d/` fragment, which the daily
cut folds into it). Nothing that identifies one customer belongs there: no
customer or deployment names or brands, cloud project IDs, internal hostnames,
service-account emails, instance slugs, or secrets. Frame a motivation
abstractly ("behind a TLS-terminating reverse proxy") and use placeholders
(`example.com`, `<your-host>`, `<instance>`).

The image excludes `docs/`, `dev_docs/`, `.claude/`, `infra/`, `tests/` and
`.github/`, with three exceptions under `docs/` that the server reads at
runtime and that therefore ship: `docs/examples/design-systems/`,
`docs/api-reference.md` and `docs/curated-marketplace-format.md`
(`tests/test_runtime_docs_ship.py` guards them). The wheel also force-includes
`docs/api-reference.md` (`pyproject.toml`,
`[tool.hatch.build.targets.wheel.force-include]`). The excluded trees may name
internal systems and private repositories, but a specific customer instance is
still written `<instance>` and no secret appears anywhere. Customer-specific
automation lives in the private infra repositories that consume this one.

Before opening a PR, scan the diff of shipped files for customer-specific
tokens.

Agnes holds only generic platform capabilities; code specific to one outside
integration that builds on them, such as a BI tool's row-rule sync, lives in
that integration's own app. `tests/test_platform_genericity_guard.py` holds
the words that must not appear in generic code, the generic capability modules
and the allowlist, with a reason per entry; a legitimate integration feature
gets an entry there.

## Issue economy

When you notice something while doing other work, the default is to fix it
now, close it as moot after an audit, or record the follow-up in the PR
description — not to file a new issue. Before filing a follow-up, verify the
claim on current `main` (issues often cite moved line numbers and deleted call
sites; if the premise is gone, close the parent) and check whether it is a fix
of about 30 minutes in one file that belongs in the current PR. Filing is right
only for a multi-file refactor with open design questions, a production change
that needs operator coordination, unclear cross-team ownership, or a fix that
would grow the current PR threefold or more. When you pick up an existing
issue, reproduce the symptom on current `main` first; if it does not fire,
close the issue with a comment that documents the audit. When filing is
justified, search the backlog first (open issues, issues closed in the last 180
days, open PRs) and file through the
[`agnes-backlog`](.claude/skills/agnes-backlog/SKILL.md) skill, which does that
search, the sibling sweep and the draft.

## Cloud-agnostic by default — on-prem parity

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
   (see [`docs/CONFIGURATION.md` → *Adding a configuration value or secret*](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret)), object storage through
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

## Container images come from our private registries

Every container image any component, instance, CI job, test harness or
development environment pulls comes from a private registry Keboola controls:
`agnes-upstream` for Agnes app builds, `agnes-releases` for everything a fleet
release or platform runs, another private Keboola Artifact Registry
repository, or a private GitHub package that
[`docs/container-images.md`](docs/container-images.md#the-registries) lists
with its approval (a CI-only image a workflow reads with its own token). That covers compose services and overlays, Terraform module
defaults, startup and host scripts, images the app pulls at runtime (data-app
runtimes, sandboxes) and `FROM` stages. A public registry — a public `ghcr.io/keboola/*` package,
Docker Hub, `gcr.io`, a public ACR — is not a place Agnes pulls from, including
as a fallback default.

- **During development** a branch may use a public image temporarily, when no
  private copy exists yet. The pull request description says so.
- **Before the merge to `main`** every reference the pull request adds or
  bumps points at a private registry, and an automatic mechanism makes the
  version the code names available there, so that raising the version in code
  is enough. The preferred mechanism is the fleet's release and platform
  manifests in keboola/agnes-fleet: they name each image by source and digest,
  and the pull request that adds the manifest checks it and its merge copies it
  into `agnes-releases`. The pull request description names the mechanism for
  each image. The source a copying mechanism reads from may be a public image;
  what a component or CI job runs is the private copy.
- **A manual copy** is the exception: only with the explicit approval of the
  person you work for, recorded in the pull request description, following
  the documented procedure and listed in its register.

Registries, mechanisms, the manual-copy procedure and the references still to
migrate: [`docs/container-images.md`](docs/container-images.md).

## No comments in code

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
- machine-readable dependency metadata enforced by tooling, including the
  release annotations beside pinned GitHub Action SHAs required by
  `tests/test_workflow_action_pins.py`.

## Keep the event loop free

Every uvicorn server process (`app`, `api`, `gateway`, and the `worker` role,
which serves its own `/readyz` and renews job leases from coroutines) serves
requests on one asyncio event loop, and the default instance is a single
process ([runtime shape](docs/architecture.md#runtime-shape)).
While synchronous code runs on that loop, nothing else scheduled on it moves:
other requests, health probes, WebSockets, streamed chat and background
coroutines all wait (threads keep running, unless the code holds the GIL). Two rules decide what leaves the loop — in an `async def` route, a
dependency, middleware, a lifespan hook or a background coroutine:

1. **A synchronous wait always leaves the loop, whatever a benchmark says:** a
   DuckDB or Postgres call (the Postgres engine is synchronous, and waiting for
   a pooled connection blocks too), an HTTP call through a synchronous client,
   waiting on a subprocess, acquiring a contended `threading.Lock`, file I/O.
   How long it takes depends on the state of the system (an exhausted pool, a
   database lock, a slow disk), not on the code, so a local measurement of
   1 ms says nothing about the 20 s it can take in production.
2. **CPU work leaves the loop when it can take more than 10 ms** on the
   largest input production can send it, not on development data: building or
   serializing a structure (the OpenAPI schema, `jsonable_encoder` or
   `json.dumps`, validating a payload), parsing, compressing or hashing
   (YAML, Markdown, ZIP, Parquet), a Python loop whose work grows with the
   data. The threshold applies to one uninterrupted synchronous stretch, and
   the PR states the measured time and the input size it was measured on.
   Work under 10 ms may stay; a thread hop costs roughly 0.05-0.1 ms, so
   offloading very short work buys little.

10 ms on the loop delays every request ready on the process by up to as much
(ten of them: up to 10 ms each, 100 request-ms in total), and it leaves a
tenfold margin below the 100 ms at which asyncio's debug mode reports a slow
callback.

How to offload without breaking anything, what the move changes and must be
listed in the PR description, how to find offenders and the incidents behind
this rule: [`docs/event-loop.md`](docs/event-loop.md).

`scripts/verify_syncmap.py` holds two partial syntactic checks. `check_async_route_blocking_repo`
blocks a direct `*_repo()` call on the loop in some async routes the diff declares or
re-declares. `check_async_blocking_on_added_lines` warns on a line the diff adds inside any
`async def` under `app/`, `src/`, `services/` or `connectors/` that calls, without `await`, a
`*_repo()` function, a known synchronous wait (file, `stat`, `shutil`, subprocess, a database
cursor, `acquire`, `time.sleep`, a synchronous HTTP client) or a plain `def` of the same module
that makes one; arguments of `asyncio.to_thread(...)` still run on the loop, so only a function
reference or a `lambda` leaves it. Both read one module and know nothing of a wait behind a
call into another module; their code and `tests/test_verify_syncmap_agent_rules.py` define
what they match, and anything else is left to review.
`tests/test_event_loop_offload_guard.py` pins the auth dependencies and a list
of routes as plain `def`, and targeted regression tests cover a few more paths
(`tests/test_blocking_routes_run_in_threadpool.py`,
`tests/test_artifacts_routes_off_event_loop.py`,
`tests/test_broker_event_loop_blocking.py`); no general check detects
blocking work elsewhere, so review holds the line there ([`REVIEW.md`](REVIEW.md#10-no-blocking-work-on-the-event-loop)).

## Bound what one request can cost

An endpoint or tool whose output grows with data caps its serialized size, and a
collection of rows caps its row count too. Pageable output (a collection, or a
document read by offset) reports truncation, and while another page exists the
response carries what the next request needs (`next`, `next_cursor`,
`next_offset`, or the fields it already has; `total` is only a count), so its
cap comes with paging, never a refusal, unless the budget cannot hold one page
(a typed error that names the setting); a documented uncapped mode (a budget
set to 0) stays. A result cut where no further page can
be read (an ad-hoc SQL result, the end of a server's read window) says it is
incomplete (`truncated`) and, where there is one, how to reach the rest.
One that materialises server-side data in memory also has a concurrency limit.
A streaming export or download keeps its response format and instead bounds its
working memory and concurrency and stops when the client disconnects. Background work in the API process
(a `BackgroundTask`, an ingest) is bounded in size and stops when the object it
serves is deleted. Review only.

## When a feature needs a rollout switch

A verified feature is available as soon as its release is deployed. Use a
rollout switch when operators need to enable the capability in stages. When
the only need is a rapid independent shutdown, use a default-on kill switch. State the operational
reason in the plan and PR when a switch is needed.

**Changes that always need an off control.** A change that sends instance data
to a new outbound destination, exports data, adds a paid external call or
opens a surface reachable without sign-in can be turned off by an operator
without a deployment. The control is a default-on kill switch, a rollout
switch that is kept as a kill switch when its rollout ends, an existing switch
that already covers the path, or configuration without which the path does not
run (a destination or credential an admin has to set). The PR names the
control. The fleet telemetry export follows
[its own rule](#telemetry-export--ask-before-a-column-or-table-is-exported)
instead.

Check whether an existing switch already controls that capability. Reuse it
across the UI, API, CLI, MCP and background jobs that deliver the same outcome.
A separate switch requires a separate operational decision. For example,
if operators must be able to pause an external integration while the rest
of a feature keeps working, identify that need before adding a switch.

A new rollout `Switch` in `app/switches.py` has `purpose="rollout"`,
`default=False`, the feature's GitHub `issue` and an `introduced` date.
Read it with `switch_value(...)` so it gates the capability on every surface.
A permanent emergency control uses `purpose="kill"` and defaults on, whether
it ships together with the capability or is kept from its rollout switch.
Permanent per-instance settings use `purpose="config"`.

**Lifecycle.** *New*: the switch exists with `default=False` and the feature
is off on every instance until its admin turns it on in
`/admin/server-config`. *Done*: the feature's owner judges it finished and
ready for every instance; a PR then flips the default to on, records
`default_on_since` and says in its description why the feature is ready.
*Removed*: within 30 days after `default_on_since` a PR deletes the switch and
its switch-off code path, or deliberately reclassifies it as a `kill` switch
with a one-line reason. A rollout switch past that window is overdue, and one still
`default=False` more than 60 days after `introduced` is stale; the weekly
lifecycle job fails on both, so a feature cannot stay dark on every instance
unnoticed.

When a feature needs a switch, name it under `## Feature switch` in its issue.
See the [backlog instructions](.claude/skills/agnes-backlog/SKILL.md) and
the [switch lifecycle](docs/feature-flags.md#lifecycle-of-a-feature-switch).

## Telemetry export — ask before a column or table is exported

Instances push aggregates to the fleet telemetry project (`src/ops_export/`; the destination tables are
`src/agnes_fleet/ops_export_schema.py` in `keboola/agnes-fleet`, the rules `docs/runbooks/ops-export.md` there).
Adding a column to a view the export reads (an `ops_*` view in `migrations/versions/`), changing what an exported column holds, or adding a table to
`src/ops_export/rows.py` decides what leaves an instance, so the person decides it, not the change.

- **Ask first.** Before writing it, ask with `AskUserQuestion` whether the column or table goes to telemetry or
  stays on the instance. Name each column, what it holds, and whether it can single out a person. Do it for every
  column added to an already exported view and every new table, also when the feature is not about telemetry.
- **Yes** — a matching fleet PR adds it to `ops_export_schema.py` (a new column appended at the end of the table's
  tuple, never in the middle or in a key), and this PR names it and says that the **Ops export tables** workflow
  must run on `main` (`docs/runbooks/ops-export.md` → *Rolling out a column or table change*). **No** — the PR
  description says the column stays out of the fleet schema.
- **Never without an explicit yes:** anything per person (an account, e-mail, user or person id, a hash of one),
  free text, prompts, tool arguments. The runbook's promise is counts, tokens, cost, latency, outcomes and names of
  tools or actions.
- **No rollout switch.** What the person decided to export ships as decided, so an export change carries no
  `Switch` (rule 19 does not apply to it).
- **Unattended run (no `AskUserQuestion`):** do not export; list the column in the final report as a decision left.

## Existing code is not precedent

Agents extend what they see, so one workaround in the codebase becomes the
pattern the next ten changes copy. Much of the existing code predates the
rules in this file and in `CLAUDE.md`: heavily commented modules, the
`os.environ.get(X) or get_value(...)` override pair, `app/support_config.py`
reading its settings from the environment, the frozen DuckDB app-state
repositories. A neighbour that breaks a rule is the thing to
migrate, not the pattern to copy — "the file next to it does the same" is
never the justification for a new instance. Before extending a pattern, check
it against the rules here and the paved paths in
[`REVIEW.md`](REVIEW.md#4-paved-paths); when they disagree, the rule wins.
Migrating the old code is not part of your change unless it is small and in
the file you already touch; otherwise record it in the PR description.

**One policy, one function.** An account, credential or access policy (password
rules, forced password change, account state at sign-in, credential surface,
admin reach, owner-only operations, name validators) lives in one function that
every entry point calls: REST, web form, CLI exchange, MCP, the bulk and the
single route, and any side effect that amounts to the guarded operation (a move
that empties and deletes a collection). A PR that adds an entry point or changes
a policy lists in its description the callers it found with `git grep` of the
function and of the raw check. Review only ([`REVIEW.md` → Paved paths](REVIEW.md#4-paved-paths)).

## A repeated mistake is fixed in structure, not in prose

When the same kind of mistake is corrected a second time — by a reviewer,
Devin, CI or a person — the fix is not another paragraph of guidance. In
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
3. **Only then write a rule** — in the right home, in [`REVIEW.md`](REVIEW.md) and in the
   sync-map below, with `none — review only` in its *CI guard?*
   column so the missing guard stays visible.

A rule without a guard is debt: it holds only while every agent reads it and
every reviewer remembers it.

## Dependencies — `uv.lock` is what ships

`pyproject.toml` declares ranges; `uv.lock` pins the exact set. The Docker
image and every CI job install from the lock (`scripts/ci/install-from-lock.sh`
— `uv export --frozen`, then `uv pip install`), so what CI tested is what the
image runs. Two rules follow:

- **Changed `pyproject.toml`? Run `uv lock` and commit `uv.lock` in the same
  PR.** CI's `lock-check` job (`uv lock --check`) is blocking — the `test`
  rollup needs it. Dependabot PRs already re-lock. The release cut is the
  one exception: it moves only the project's own version line in `uv.lock`
  (`scripts/release_cut.py`) and never runs `uv lock`, because a newer uv
  rewrites the lock header and `release-cut-approve.yml` then refuses the cut.
- **Never let tooling re-lock for you.** `uv run`, `uv sync`, `uv export` and
  `uv tree` rewrite `uv.lock` whenever it is behind `pyproject.toml`; pass
  `--frozen` (the repo's hooks already do). A dirty `uv.lock` you did not mean
  to change is `git checkout -- uv.lock`, never a commit.

Build the local venv from the lock, with the extras the test lanes need:

```bash
uv sync --frozen --extra dev --extra server --extra extraction --extra session-analysis
source .venv/bin/activate
```

`uv sync` creates `.venv` with the interpreter `.python-version` names (a
`UV_PYTHON` in your shell overrides that, and 3.14 is outside the project's
bound) and installs exactly what `uv.lock` pins; `--frozen` keeps it from
rewriting the lock. Keep the venv activated while you work: tests call host
scripts through `python3`, which has to resolve to `.venv/bin/python3`.
`uv pip install ".[dev,server,extraction,session-analysis]"` is not the
same thing: it resolves `pyproject.toml`'s ranges afresh, so the venv drifts
from the lock as soon as a dependency releases (on 2026-10-26 it picked
starlette 1.10.0 and click 8.5.0 against the locked 1.3.1 and 8.3.2, and the
smoke lane failed on the newer click and starlette while CI, installing from
the lock, was green). The image installs `extraction` and `session-analysis`,
and CI's test shards install `dev server extraction`
(`scripts/ci/install-from-lock.sh` in `.github/workflows/ci.yml`: the same
locked set through `uv export --frozen` and `uv pip install`, for environments
without a project venv). Without those extras, tests fail locally with
`extraction_dependencies_missing` while CI is green.

## PR ticket requirement

Every agent creating a PR in this repository follows this rule, including
drafts, documentation changes, internal refactors and release work. Resolve
the ticket before creating the PR through the CLI, an API or a web UI:

1. If the task already establishes the ticket, use it. If the ticket is
   missing or ambiguous, explicitly ask the user which ticket the PR belongs
   to and wait for the answer. Do not guess a ticket from a similar title or
   treat silence as permission to proceed without one.
2. If the user says no ticket exists, require a ticket to be created before
   opening the PR. A concrete exception, such as restoring service during an
   urgent production outage, may proceed without one; explain why this PR
   needs to proceed without a ticket. A small diff, a draft, or the words
   "hotfix" or "no ticket" alone are not a justification.
3. Fill the PR body's `## Ticket` section with the full Linear ticket link.
   For an exception, put `No ticket — <specific reason for the exception>`
   directly in that same section, in place of the ticket link. Do not put
   the reason only in another section, a comment or the chat. Empty sections,
   template instructions, `N/A`, and a bare statement that no ticket exists
   do not satisfy the requirement.

Use [the PR template](.github/pull_request_template.md), including when
supplying a custom body with `gh pr create --body-file` or an API. Keep any
relevant GitHub issue-closing reference alongside the Linear link; it does
not replace the `Ticket` section. Preserve the ticket link or exception
reason when updating the PR body.

For example, a ticketless emergency PR can use:

```markdown
## Ticket

No ticket — Production sign-in is unavailable; restoring access cannot wait for ticket creation.
```

## Landing a PR — the merge queue is the gate, not the review badge

What merges a ready (non-draft) PR is GitHub's **merge queue** on `main`
(since 2026-09-07; `docs/RELEASING.md` → *Landing PRs through the merge
queue*), and what decides whether a PR may *enter* the queue is the ruleset's
one-approval rule, evaluated by the queue itself — ruleset bypass does not
apply inside the queue, so a bypass actor's own unreviewed PR is refused like
anyone else's. For an organization member's PR that approval comes from a
clean Devin verdict (`.github/workflows/devin-clean-approves.yml`, added in #2339, approves on
"No Issues Found" and dismisses its approval when a later verdict lists
issues), so the gate reads **CI green + Devin clean = the author queues**. An
outside collaborator's PR needs a human approval; the release-cut PR is
approved by `release-cut-approve.yml`, and by a human only while its token is
missing — a human queues it, except a back-merge from `release-branch-cut.yml`,
which the release orchestrator (`agnes-release`) may queue itself; either way
only once its required checks are green and the approval names the current
head (`gh pr merge <N> --merge --match-head-commit <approved sha>`).

A same-repository PR targeting `main` by the pinned Keboola Development Runtime
App is also eligible: actor `348476270` (`BOT_kgDOFMVTbg`), App `5484898`.
This runtime exception deliberately pins the approval issuer to
`github-actions[bot]` (actor `41898282`) and is enabled only while the bridge
uses its Actions-token fallback. Configuring `DEVIN_BRIDGE_TOKEN`, or disabling
Actions-created approvals, disables this runtime path. The dedicated-credential
setup remains available for organization-member PRs; enabling it for runtime
PRs requires a separate reviewed change that observes and pins the dedicated
issuer in both the workflow and controller, with the same receipt checks.
Changing credentials never implicitly trusts the new issuer.
The exception admits no other author bot. It requires completed Devin analysis on
the current head from the pinned Devin actor, every review thread resolved,
and the existing clean-verdict or fully-accounted-for findings rule. A skipped
analysis and a security finding without a fresh clean verdict still block.
The bridge rechecks the evidence around approval and records the exact review
ID, head, verdict, workflow source, run and attempt in its job log. The runtime
receipt also fingerprints the verdict's ID, exact body, commit, state and actor.
An earlier approval is reused only while its source, completed attempt and
emitted receipt remain verifiable for the current head and verdict; invalid
receipts are replaced after fresh checks, while an unfinished issuing attempt
is allowed to finish. The runtime controller must verify that receipt against
the trusted default-branch workflow
before treating `github-actions[bot]` as an allowed approver; its login or a
review-body marker alone is insufficient. Resolving a thread is not evidence
that a fix works: the author must verify the fix or record a reasoned disposition
before resolving it. This is an automated approval, not a human approval, and
it changes neither CI requirements nor merge-queue admission rules.

Devin's approval holds only for a head Devin has analysed: a push dismisses
it, and it comes back once Devin's "Devin Review" status lands on the new
head saying the analysis completed (a status saying the review was skipped approves nothing, and the PR then needs a person); a later Devin review that lists issues dismisses it too. What follows from that, for an agent or a person:

- **Make the PR ready as soon as it is finished — that is what starts the
  review.** Devin reviews ready (non-draft) PRs, typically about 15 minutes
  after the PR goes ready, and ignores drafts, so a
  finished PR left in draft waits for a verdict that never comes, and without
  that verdict there is no approval and no queue entry; a draft also gets only
  the light CI lane: no test shards, `Web` checks or frontend gates, only lint,
  the guards lane and the markdown lane. Draft is for what is
  genuinely unfinished or what you deliberately do not want merged — work in
  progress, a PR blocked on a question, one
  opened for discussion, a stack's safety-net branch
  (`gh pr create --draft`) — not for a change that is done and waiting to be
  looked at. Flip it when the change is complete, its `changelog.d/` fragment
  is in, the lane you owe is green, and the person you work for has shown they
  want the change shipped (their intent, not a particular phrase); an agent
  that cannot tell from what they asked for leaves the PR in draft and asks.
- **Arm autofix at un-draft time, auto-merge when `pr-next-step` says so.** *Autofix* — Claude Code desktop's
  CI monitor (the CI popover's checkboxes, or `ccd_pr set_monitor` with
  `auto_fix` + `address_comments`, one switch on this machine) — wakes the
  session on CI failures, merge conflicts and review comments, so Devin's
  findings get addressed rather than polled for; without the desktop app, run
  `python3 scripts/dev/pr_next_step.py <N>` (skill `pr-next-step`) after every
  push, since Devin posts a review only when it has findings and its
  `Devin Review` commit status is what says it is done. *Auto-merge* (next
  bullet) hands the PR to the queue; arm it in the `auto-merge-off` state,
  after Devin's verdict, so a send-back does not mean disarming it again. A
  clean verdict posts no comment and wakes no monitor: run
  `python3 scripts/dev/pr_next_step.py <N> --watch` to learn when to arm. The sequence
  is: ready → Devin review → findings addressed → clean verdict approves →
  queue. The bridge's approval holds only for a head Devin has analysed: a
  push dismisses it, and it comes back once Devin's `Devin Review` status on
  the new head is `success` and two minutes old (#3619), so an armed PR cannot
  reach the queue with a head Devin has not seen.
- **To land a ready PR, queue it:** `gh pr merge <N> --merge --auto` (or "Merge when ready" in the UI). The queue builds `main`
  plus your PR plus whatever else is queued, runs the required checks on that
  merged result once (`ci.yml` runs on `merge_group`), and merges. The merge
  method is the queue's (merge commit), set in the ruleset, not per PR.
  GitHub deletes the head branch after the queue merges it (repo setting *Automatically delete head branches*).
- **An ejection is posted to the PR.** When the queue removes a PR for failed
  checks, a timeout or a conflict, `.github/workflows/mq-ejection-comment.yml`
  runs `scripts/ci/mq_triage.py triage <N>` and comments on the PR, addressed
  to its author: the cause class, the merge-group runs and failures, and the one
  next step (fix it here, re-queue, or wait until the PR queued ahead that
  caused it has left). When the triage cannot classify the removal, the comment
  says so. A landing or a manual removal posts nothing. The
  `merge-queue-babysit` skill says what each class allows.
- **A PR sitting `BEHIND` is normal.** `main` no longer requires an up-to-date
  branch. Do not merge `main` into a PR because `main` moved; the queue tests
  the merged result. Sync before a build wave, before review, and when a
  reviewer asks for it — not on every `main` move.
- **Waiting on a gate is a `BLOCKER` with an owner, not a wait.** Name the gate
  and who opens it — for a member's PR that is Devin's verdict (fix what it
  flagged, resolve the threads, and push or wait for Devin to analyse the
  head — a rebase counts once Devin's status lands on the new head); for an outside
  collaborator's PR — or the cut PR while `release-cut-approve.yml` has no
  token — a named human approver — in the PR or the
  issue, and re-ping that person every two hours until it moves. Two long autonomous runs lost 18 h and 33 h each modelling
  "needs an approving review" for a badge that was never the gate (#2295).
- **Un-draft only when you would merge as-is**: "ready for review" means
  "ready to merge", and nobody will come back to ask whether you meant it. Where a human approval is the gate — an outside
  collaborator's PR, or the cut PR while its approver has no token — name that approver at un-draft time, so the
  blocker has an owner from the first minute; for a member's PR the approver is
  Devin's verdict and there is nobody to name.
- **Bypass is the exception, with a stated reason.** `internal` members can
  merge around the queue (`gh pr merge <N> --merge --admin`) for a hotfix, the
  cut PR, or a PR Devin never analysed after its last push (no "Devin Review"
  status on the head) and so never approved; required CI
  still applies. Say why in the merge commit or a comment. Everything else is
  queued.
- **The hand-driven merge trains are retired.** CHANGELOG fragments removed
  the collisions the train driver used to resolve; the queue does the rest.
- **The release-cut PR goes through the same queue.** Queue it after the
  feature PRs you want in that version have landed; a fragment merged after
  the cut PR opened rides the next cut, and a cut PR that conflicts with
  `main` is closed and re-dispatched, never resolved by hand
  (`docs/RELEASING.md`).
- **Every agent-created PR carries its ticket link or a concrete exception reason** in the
  body's `Ticket` section ([PR ticket requirement](#pr-ticket-requirement)).
  A PR answering a client-reported problem also names its tracker ID, so the
  client-side issue links back to what shipped; the rules are in
  `.claude/skills/agnes-feedback-triage/SKILL.md`.

### Keep a PR small enough for Devin

Devin skips a diff over its size limit (`Review skipped: diff exceeds the size
limit`), and then nothing can approve the PR. The limit is not documented and is
not a line count of the final diff: a PR of about 44,000 changed lines was
analysed and one of about 35,000 was not. Above about 20,000 lines most PRs were
skipped. Check `git diff --shortstat origin/main...HEAD` before opening a PR from
a large branch.

- A long-lived branch, such as one a separate test instance follows, lands on
  `main` in parts while it grows, not in one merge at the end. PRs into such a
  branch do not run the full CI (`ci.yml` runs on PRs into `main`, `integration`
  and `release/**`), so its failures appear only on the way to `main`.
- Cut along the branch's own first-parent history
  (`git log --first-parent --oneline origin/main..HEAD`): each part is `main`
  plus the branch up to a point where it built and the smoke lane passed, so
  each part is an ancestor of the part above it
  (`git merge-base --is-ancestor <lower head> <upper head>`). Parts cut
  separately are not ancestors, and then the diff against the lower part is as
  large as the diff against `main`. Cutting by directory tends to fail,
  because imports cross the layers. When one merged change is too big alone,
  cut inside its own commits.
- Put every migration in the bottom part. Migration renumbering only handles
  PRs into `main`; if a migration cannot go first, the change cannot be
  stacked, so tell the person you work for.
- Stack the parts. Only the bottom one targets `main`; each next one targets
  the branch of the part below it, so `gh pr diff <N> --stat` shows only its
  own changes. Open every part ready for review: Devin does not review a draft.
- While a part is stacked it gets no CI: run the impacted lane locally and
  settle its `Devin Review` status and threads. Never rebase or force-push a
  part that has a part above it; merge `origin/main` into it instead. Do not
  arm auto-merge or queue a stacked part: it would merge into the part below.
- When the part below merges, GitHub retargets the next one to `main`. A base
  change starts no CI, so push: `git fetch origin && git merge origin/main`,
  resolve, `git push`; if the merge changes nothing, push an empty commit. Devin reviews the part again after the retarget, on the
  unchanged commit and after that push: plan one more round of findings per
  part. Arm auto-merge only after the retarget and that push.
- Each part passes CI by itself, carries its own migrations in order and ends
  with a finished `Devin Review` status. Check that status on every part, then
  close the original PR with a comment linking the parts.
- Closing and reopening the same diff does not help.
- Files marked `linguist-generated` in the root `.gitattributes` do not count
  toward the limit. Mark only files a tool generates.

`pr-next-step` reports this as `devin-diff-too-large`. A manual approval of an
oversized PR is the decision of the person you work for, never the default.

### Commits and attribution

Keep commit messages clean and concise. The `Co-Authored-By: Claude …` commit
trailer and the standard Claude Code footer in a PR body are accepted, since
the agent tooling appends them. Nothing else advertises AI authorship: not
commit subjects, commit bodies beyond that trailer, PR titles, code comments
or docs.

## Tests are the exception, not the default

Most tests agents wrote here broke for reasons that were not bugs — copy,
markup, a refactor, a hardcoded list — while the failures that caught real
defects came from whole-surface checks. Evidence and the cleanup:
[`docs/superpowers/specs/2026-10-08-test-diet-design.md`](docs/superpowers/specs/2026-10-08-test-diet-design.md).

**Default: no new test.** A change is verified by running it: the existing
tests the impacted lane selects, the app, the CLI, the smoke run. To run the
app the way a user does and keep the evidence, use the
[`verify-agnes-app`](.claude/skills/verify-agnes-app/SKILL.md) skill.

**A new or uncovered feature gets basic coverage:** its main use case, one
refusal and one boundary — a handful of tests at whatever level is cheapest
to make real (an end-to-end call through the API, the CLI or the page counts),
never one per line, field or variant. Verification reaches further than the
tests: run the main use case on every surface the changelog fragment or the user
docs name (web chat, REST, CLI, MCP), against each existing reader of a state the
change adds to an existing object (an end date, a status), and, for a readiness or
preflight check, against each precondition the executor refuses on; the PR's
validation section shows each run.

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
`CONTRIBUTING.md`, `CLAUDE.md` and `REVIEW.md`, the `tests/db_pg` contract,
migration and schema tests, `tests/remote`, `tests/e2e`, and the whole-surface
sweeps. For those, the code or the test is fixed.

**CI refuses the kinds it can detect; review covers the rest.** No CI check
counts test lines or caps how many tests a PR adds.
`tests/test_test_value_ratchet.py` refuses a new test that asserts nothing,
copies or nearly copies another test of the same file, reads one source file
and asserts a string in it, waits with a fixed sleep, starts a process,
builds its own app, or compares whole rows (`SELECT *`, `to_jsonb(t)`) read
before a migration call with whole rows read after it. Existing cases are frozen per file in
`tests/test_value_ratchet_frozen.json` and the counts only go down. Reviewers
(Devin through `REVIEW.md`, the `/agnes-review` team) point out the rest as a
recommendation, and the PR description names the exception each new test uses.

**TDD applies only to a test this rule allows:** write it first and watch it
fail. This overrides the superpowers `test-driven-development` skill and the
TDD steps in `writing-plans`, `executing-plans` and
`subagent-driven-development`; a plan contains no test task outside the cases
above. How to apply the rule: `agnes-test-writing`; how to delete a test with
evidence: `agnes-test-pruning`.

## Testing conventions

**A pull request's test CPU has a budget.** The `suite-cost` job in `ci.yml`
(`scripts/ci/suite_cpu_ratchet.py`, part of the required `test` check) adds up
the recorded `.test_durations` seconds of the tests the PR adds to the test
files it changes, takes away those it removes, and charges 0.5 s per test with
no recorded duration (a parametrised test counts per literal case, three when
the cases are computed). Growth past 5 s fails the check, which is about ten new
tests. The way out is the one `CLAUDE.md` already allows: add one file
`tests/suite_cpu_exceptions/<slug>.json` holding
`{"file": "tests/test_x.py", "exception": "bug"}`, where the exception is one of
`new_feature`, `bug`, `security`, `non_obvious_logic`, `frozen_pair_contract`,
`whole_surface_sweep`, and say why in the PR description. The slug is free-form
(the test file's path with `/` as `-` is the usual choice); the check fails on a
file that is not that exact shape, names no test file or an unknown exception,
or gives a test file a different exception than another entry does. The
exception lives in a file, not in the PR body, because a body edit does not
re-run CI and the required check could never see it, and it is one file per
exception, not one shared list, so two pull requests never edit the same lines
(the way `changelog.d/` replaced edits to `CHANGELOG.md`). Moving or renaming tests costs nothing
(growth is net), and so does pruning, which pays for the next test.

Whether a change needs a test, and how to write the few that do, is in
[Tests are the exception, not the default](#tests-are-the-exception-not-the-default) and the
`agnes-test-writing` skill; deleting with evidence is `agnes-test-pruning`;
cutting an area's tests down is `agnes-test-review`. The conventions below are
the ones reviewers check by reading a test that is allowed.

**Phone widths are not tested until the mobile interface is supported.** A browser
test, CSS assertion or mocked media query checks tablet (768 px) and desktop widths only.

**API tests share one app.** When a test is allowed at all, a function-scoped
fixture does not call
`create_app()` (about 430 ms each); it requests the session-shared
`shared_app`, or `seeded_app` for the four seeded role users and their tokens,
and redirects `DATA_DIR` per test, which repositories read at call time:

```python
@pytest.fixture
def my_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app)
```

Use `seeded_app_fresh` only when the test runs the ASGI lifespan itself, GETs
`/uploads/...`, or asserts on app construction.
`tests/test_shared_app_contract.py` enforces this and names the fix.

**A visibility/filtering assertion needs a non-admin caller as its proof.**
`Admin` is a god-mode short-circuit on every authorization check (see
`app/auth/access.py`'s module docstring) — a test that asserts what a caller
can see, which rows are filtered, or which names/values are readable, while
calling *only* as an admin, passes identically whether the underlying gate
works or is completely broken. This is not hypothetical: a broken
alias-visibility migration reached review because every non-admin fixture
seeded its provenance row explicitly, and every test that omitted it
happened to assert through an admin token — silently vacuous instead of red.

- The primary assertion for a visibility property must go through a
  non-admin caller (an ordinary user, a scoped `AgentPrincipal`) that is denied or narrowed by construction — e.g. a
  fixture uploaded/owned by someone else, a grant deliberately withheld.
- An admin-sees-everything case is legitimate and worth keeping, but as a
  **named sibling** ("positive control"), never the only case — see
  `tests/db_pg/test_facts_read_pg.py` (`test_count_visible_edges_for_
  collections_admin_sees_everything` next to its caller-scoped sibling) and
  `tests/test_api_collections.py` (`test_admin_search_sees_all` next to
  `test_search_fail_closed_excludes_ungranted`) for the pattern.
- There is deliberately no automated guard for this: a grep for "admin"
  cannot distinguish an admin-only visibility claim from the many legitimate
  admin-only tests (admin-gated endpoints, seeding helpers, unrelated
  assertions) without a false-positive rate that gets the check disabled.
  Reviewers (`agnes-reviewer-rbac`) apply this by reading the assertion, not
  a script.

**Feature coverage says how much effort a new test deserves.** A feature is
something a user or API caller relies on: an API router module, a CLI command
group, a connector, an MCP foundation tool, a page or a worker job kind, all
derived from the code by `scripts/dev/feature_coverage.py`. Each one should
have a test at some level, end to end through the API, CLI or page included.
The merge queue measures it: `scripts/dev/feature_trace.py` records which
product functions the full suite ran, and the `feature-coverage` job in
`ci.yml` reports the covered share and the uncovered features by area. Before
writing a test, run `python3 scripts/dev/feature_coverage.py --feature <path or
name>`: a covered feature gets a new test only under a named exception, an
uncovered one gets basic coverage (the main use case, one refusal, one
boundary), a handful of tests. `--uncovered` lists every gap. It reads the
latest artifact of a commit that landed on `main`, through `gh`, and, without one, falls back to a
static proxy (a test file names the feature) and says so. The weekly
`test-health` report adds a sampled mutation score per area as an overview;
it is never a target, a gate or a per-PR warning.

## Verification loop

Before claiming a change is done, run the checks cheapest-first and fix what
fails until each passes:

```bash
python3 scripts/verify_syncmap.py                                       # instant, no venv
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q   # one to two minutes
/agnes-review                            # judgment only, once the above are green
```

`scripts/verify_syncmap.py` covers the sync-map rows that have no test guard.
The ordering is the point: anything a script can decide should never cost an LLM
reviewer a finding. The step-by-step loop (which guards to run for which diff,
how to treat WARN findings, when to add a new check) is
`.claude/skills/verify-agnes-change/SKILL.md`.

**The pre-push gate.** A `PreToolUse` hook (`scripts/dev/pre_pr_guards.py`,
from `.claude/settings.json` in Claude Code and `scripts/codex_hook.py` in
Codex) runs before an agent's `git push` (not `--dry-run`, not a branch
delete), `gh pr create` and `gh pr ready`, and refuses the command while a
check it ran fails. It checks the commit the command sends (the push's source,
`HEAD` otherwise, in the directory a `cd` or `git -C` before it names), not the
working tree: a dirty tree or another source is checked out into a temporary
worktree first. A command that moves `HEAD` before the push (`git commit &&
git push`) is refused with a request to run the two separately, since the gate
cannot see the commit that does not exist yet; a source other than `HEAD` or
a local branch is not checked (NOT RUN). It runs only the checks that commit's diff against
`origin/main` touches, in parallel:

| Check | Runs when the diff changes |
|---|---|
| the `guards` lane | anything but documentation |
| `python3 scripts/inline_style_ratchet.py` | `web/src/` |
| `python3 scripts/ci/suite_cpu_ratchet.py <origin/main> <HEAD>` | a test file, `.test_durations` or `tests/suite_cpu_exceptions/` |
| `ruff check .` (the `.venv`'s ruff) | a `.py` file or `pyproject.toml` |
| `pnpm --dir web precheck:check` | `web/`, when pnpm is the version `web/package.json` pins and `web/node_modules` holds the oxfmt and oxlint versions `web/pnpm-lock.yaml` pins |

Each check has a time limit, `check_timeout_seconds` under
`[tool.agnes.pre_push_gate]` in `pyproject.toml`; a check over it is stopped
and reported NOT RUN with the reason, as is one whose environment is missing
(no `.venv`, no `web/node_modules`, tool versions other than the branch pins).
NOT RUN never blocks. A documentation-only diff skips the gate, and a
commit that already passed against the same `origin/main` passes again at no cost. `AGNES_SKIP_PRE_PR_GUARDS=1` skips it,
for emergencies. Every check run that stops or passes, and every bypass, is
appended as one JSON line to
`agnes-pre-push-gate.jsonl` in the git common directory
(`git rev-parse --git-common-dir`), shared by all worktrees and never
committed; that log is how the gate's effect is measured.

The gate also reports, without ever refusing a command, the scenario evidence
the change needs (`scripts/ci/pr_evidence.py`, rules in
`scripts/ci/pr_evidence.json`). From the diff against `origin/main` it lists
the surfaces the change reaches (web, API, CLI, MCP, chat, background, the iOS
and macOS apps, deployment) by changed path and by what the lines the diff
adds to a changelog fragment or user docs name. The bar is the change's main scenario
run on the last commit with its observed result: the Validation section names
the commit and says what the run returned or showed. A named commit older than
the last one still counts when the commits after it change no behaviour path;
otherwise the report names the surfaces those commits touch, since only the
scenarios through them need a new run. Before the pull request exists (a push
with none open) it prints what will be needed; at `gh pr create` it reads the
`--body`, `--body-file` or `$(cat <<'EOF' …)` description from the command, and
at `gh pr ready` or a push to a branch with an open pull request it reads that
pull request's description. Statuses: `missing` (no filled-in Validation or
Evidence section), `no revision named`, `run on an older commit`, `no observed
result recognised` (it cannot judge the wording, so it reports instead of
guessing), `present`. Whether the run is the main scenario stays a reviewer's
call. The `PR evidence` CI job runs the same report on every pull request
description. The gate's message reaches a Claude Code agent through the hook's
`additionalContext` and a Codex agent through `scripts/codex_hook.py`.

### Test lanes — what to run locally, and what CI runs

**Broad suites are CI's job, not yours.** The full suite is ~65 000 tests: 10
`test-shard` and 10 `test-pg` parallel jobs in CI. The fast lane, once the
3-minute local gate, had grown past 37 000 tests by 2026-10 because new tests
land without a recorded duration. Running either before every push — then
again after each review round — is where a two-line fix turns into a two-hour
merge, and several sessions doing it at once on one laptop saturate it. It
buys nothing CI is not about to compute: the smoke set and the impacted tests
on the PR, a stratified sample there when the diff is too broad to target, and
the full suite in the merge queue.

**The local gate is the smoke lane, and the root `conftest.py` enforces it.**
The smoke set is a curated list in `scripts/dev/impacted_tests.py`
(`SMOKE_TESTS` plus the always-run guards and the repo-wide gates): the app
boots and serves, every parameter-free GET and mutation route on both backends,
the OpenAPI snapshot and the API design rules, the CLI help and CLI↔API parity,
the audit, registry and switch guards, the changelog guard. It finishes in one to
two minutes at `-n 4` (target: three minutes on a laptop), and
`tests/test_test_lanes.py` caps its recorded runtime. `--lane impacted` stays
available when you also want the tests your diff touches.
Outside CI (no `CI=true` in the environment), a run that would be broad stops
before collection with a pointer back here: the fast lane, the whole suite
(`tests/`, `connectors/` or the repository root as an argument), and an
impacted lane whose diff is too broad to target. `--broad-local` overrides the
stop; use it to reproduce a CI failure a narrower run will not show, at
`-n 4`. Running named test files or a narrower directory is never stopped,
and neither are `--collect-only` and `--shard-files`. Under load a single
failure is unproven until it reproduces on an idle machine — never push or
report a red you have not reproduced. Locally `-n auto` is capped at 6
workers, each a ~430 MB process; many sessions share one laptop, so do not
raise the cap. And do not re-run a lane because `main` moved: CI is about to
test that head anyway.

| Lane | Command | What it is |
|---|---|---|
| `smoke` | `pytest tests/ connectors/ --lane smoke -n 4 -q` | The local gate: the smoke set above, about 700 tests. CI runs it on every PR too. |
| `guards` | `pytest tests/ connectors/ --lane guards -n 4 -q` | The cheap whole-surface guards and registry sweeps in `scripts/dev/guards_lane.txt` (files or node ids), about 2 000 tests in under a minute. The pre-push gate (see *Verification loop*) runs it before an agent's `git push`, `gh pr create` and `gh pr ready`; CI runs it as the `guards` job on every non-documentation pull request. |
| `impacted` | `pytest tests/ connectors/ --lane impacted -n auto -q` | Only the test files this branch's diff plausibly touches. When the diff is too broad to target (a merge magnet like `src/db.py`, or a match set covering >25% of the suite's runtime) it stops locally instead of running the fast lane; with `--broad-local` it falls back to `fast`. A diff no test file names runs the always-run doc guards and the repo-wide gates. Inspect the selection with `python3 scripts/dev/impacted_tests.py --json`. |
| `fast` | `pytest tests/ connectors/ --lane fast --broad-local -n 4 -q` | Not a local gate. Every test whose recorded runtime sits under the ~150 ms floor a test pays the moment it builds a `system.duckdb`, **plus every test with no recorded duration in a file your branch changed**. A test with no recorded duration in a file you did not touch is judged by the recorded tests of its file (or, for a file with none, of its directory), and a file the lane would empty is never imported. |
| full | `pytest tests/ connectors/ --broad-local -n 4 -q` | CI runs this in the merge queue by default (and when a full-suite trigger fires under `MERGE_QUEUE_SCOPE=selected`), on about 10% of queue entries under `MERGE_QUEUE_SCOPE=selected` in the non-blocking `cq-plus-*` jobs, on pushes to `main`/`integration`/`feature/**`, nightly, and on a PR that carries the `full-ci` label. Locally only to reproduce a CI failure. |

Two things every lane needs. Activate the venv (`source .venv/bin/activate`),
not just call `.venv/bin/pytest`: some tests shell out to host scripts such as
`scripts/ops/agnes-compose-file.sh` that use whichever `python3` is on `PATH`
for PyYAML, so without an activated venv `tests/test_startup_chat_egress_profile.py`
fails locally while CI is green. And always pass `connectors/` next to
`tests/`: every connector keeps its tests beside its code, so `tests/` alone
silently skips them.

For a focused check of the GoogleSQL lexer’s scaling, run
`.venv/bin/python scripts/dev/googlesql_benchmark.py` from any worktree.
Concurrent callers on the same machine share one run of all ten cases. A
successful result is reusable for 24 hours with matching source, interpreter
and host inputs. Waiting for the producer and executing the benchmark share a
five-minute timeout. A timeout fails the local check. Use `--fresh` to measure
again. Successful calls print JSON with
the outcome and the benchmark process's user and system CPU time. The local
`--lane impacted` run shares this measurement when it selects all ten cases.
A pytest node ID such as
`tests/test_bq_pushdown_googlesql_reading.py::test_googlesql_reading_check_is_linear`,
a partial selection and CI all measure the selected cases afresh.

When a CI main shard selects the benchmark, its step summary compares the
earlier prediction to the fresh pytest cases. The `googlesql-shadow-v1-*`
artifact records the donor, the number of matching cases and the measured
CPU and case times. A predicted pass followed by a failure is a false green.
A prior observation can supply a pass only when its whole workflow succeeded.
A newer failed workflow with the same inputs can therefore hide an older pass
even when another test caused the failure. The reported savings estimate applies
to this reuse policy. Same-repository PR observations are telemetry, and only
the fresh suite decides the merge check.

**A documentation-only change needs no lane.** Run
`python3 scripts/verify_syncmap.py` and the always-run doc guards listed in
`scripts/ci/ci_scope.py` (`ALWAYS_RUN`), and stop there. A lane over prose
computes nothing CI will not, and on a shared host an over-parallelised lane
produces phantom failures that cost more to disprove than the run was worth.

What CI treats as documentation-only is decided by `scripts/ci/ci_scope.py`: a
pull request or merge-queue entry in which every changed path is a root-level
`*.md`, `LICENSE`, a `*.md` under `docs/`, `.claude/`, `.github/` or
`changelog.d/`, or any file under `docs/product/product-pages/` (the product
pages and their generator, published as artifacts, never shipped or tested by
the suite). Such a diff skips the test matrices and `docker-build` and runs
only the `docs-tests` job: the test files measured opening a changed file or
listing one of its directories, the test files whose string literals hold its
full path, the test files added or changed since the measurement that name it,
and `ALWAYS_RUN`. The daily `coverage-map` workflow measures this:
`scripts/ci/markdown_reads_plugin.py` records which test file opens which
tracked `*.md` and lists which directory (in the test process and in the Python
subprocesses it starts) and uploads the table as the `markdown-reads` artifact.
A file added since that run also selects the tests that read its directory's
other markdown. Without the artifact the lane falls back to the test files
whose string literals name the changed tree. A non-markdown file
under those trees, or a markdown file that non-test runtime code names
(`docs/api-reference.md` is rendered by the web and CLI, root `README.md` is
named too; the contributor router `CLAUDE.md` is not, as runtime code only
names the analyst workspace's file of that name), is a code change and gets the
scope in
[What CI runs, per event](#what-ci-runs-per-event). `release.yml` decides
whether to build an image with its own rule, `scripts/ci/docs_only_change.py`.

Every lane prints which lane ran in the pytest header and a kept/deselected line
in the summary, so a green run can never be mistaken for a full one. Machinery:
the root `conftest.py` and `scripts/dev/impacted_tests.py`; ratchets in
`tests/test_test_lanes.py`, including the stop on broad local runs and a check
that no agent instruction names the fast lane as a command without
`--broad-local`.

The weekly `test-health` workflow (`.github/workflows/test-health.yml`) reports test inflow per merged PR, suite CPU time from `.test_durations` and merge-queue failures in its job summary; run the same report locally with `python3 -m scripts.dev.test_health_report --since "7 days ago"` (add `--with-ci --with-coverage` when `gh` is signed in).

**Coverage-based selection is opt-in per repository.** The daily `coverage-map` workflow (`.github/workflows/coverage-map.yml`) records which tests execute which functions and uploads the map as the `coverage-map` artifact (90 days), leaving out setup and teardown contexts and any scope that more than `map_filter.hub_test_file_share` (`selection_rules.json`) of the test files execute. `python3 -m scripts.ci.coverage_select --base <sha> --head <sha> [--map <map.json.gz>] --print-pytest-args` prints what that selection would run for a diff. Its rules are data in `scripts/ci/selection_rules.json`: the full-suite triggers, the path-to-test rules, the always-run guards, the whole-tree guards a Python change selects, the Postgres-tier magnets, the patterns that read a migration's tables and the file-type tables. `python3 scripts/ci/selection_recall.py [--map <map.json.gz>]` replays `tests/fixtures/selection_recall_dataset.json` (faulty changes with the tests that failed, plus typical changes for size) through it and prints recall and selection size; without a map it evaluates the rule layer only. A new rule is justified by that output, not by a guess.

The repository variable **`PR_SELECTION`** chooses what a pull request runs. Unset, or any value other than `coverage`, is today's impacted lane and sample, unchanged. `PR_SELECTION=coverage` makes `decide` download the latest `coverage-map` artifact of `main` and run `coverage_select` on the PR's diff: the shards run exactly the selected test files and test ids (plus what an ejection retest adds; for a *hot scope*, a changed function so many tests pass through that its covering tests exceed the `hot_scopes` thresholds in `selection_rules.json`, the pull request runs only the covering tests close to it — a small footprint, or a test file that names the function or its module — plus a sample of the rest seeded by the head SHA, while `coverage_select` without `--sample-hot-scopes`, as the merge queue and the weekly replay call it, keeps every covering test), a full-suite trigger from `selection_rules.json` still gives the full suite, and a markdown-only diff still takes the docs lane. With no artifact (never built, expired, download failed) the selector runs its rule layer only and the step summary says so. `scripts/ci/shard_files.py` packs a test id by its recorded duration (the sum over its parametrizations; an unrecorded id weighs the median test of its file, else of the suite), and `conftest.py` collects only that id from its file. The `decide` step summary lists the selector that ran, the selection size and its share of the recorded runtime. The `full-ci` label still wins. Change it with `gh variable set PR_SELECTION --body coverage`; `gh variable delete PR_SELECTION` reverts the next run.

**The full suite on pull requests.** Under either selector a pull request can still end up with the full suite: a full-suite trigger of the coverage selector (a file or section every test depends on, an unknown file type, more than 500 changed files), a selection too long to hand to the test jobs, an ejection retest that could not be planned, an unclassifiable diff, or a selector error. The repository variable **`PR_FULL_SUITE`** decides what happens then. Unset, or any value other than `queue-only`, keeps that behaviour. `PR_FULL_SUITE=queue-only` leaves the full suite to the merge queue, which runs it for every entry: where the full suite was asked for, the pull request runs the smoke set, the test files it changed and what the selector chose for the rest of the diff; a selection above 75% of the recorded runtime (`PR_SELECTION_CAP` in `scripts/ci/ci_scope.py`), or one too long for the test jobs, is cut to the smoke set, the changed test files while they fit under the cap, and a sample of the rest seeded by the head SHA up to 30% of the recorded runtime; an unclassifiable diff or unreadable `.test_durations` runs the smoke set in one `test-shard` and one `test-pg` (`scripts/ci/shard_files.py` packs an unreadable durations file as if every test file weighed the same). The test files the merge queue left failed or unfinished always run: they are never sampled out, and when they do not fit under the cap, or the retest could not be planned, the pull request runs the full suite, so a green `ejection-retest` still means they ran. A selection under the cap, the docs lane and a draft's light lane are unchanged, and the `guards` job runs as before. The `full-ci` label still runs the full suite, and a full-suite trigger no longer skips the tests of a hot scope changed in the same diff. The `decide` step summary names the rule that applied and what was left for the merge queue. Turn it on with `gh variable set PR_FULL_SUITE --body queue-only`, off with `gh variable delete PR_FULL_SUITE`; see `docs/RELEASING.md` → *The full suite on pull requests* for what to measure.

**A merge-magnet change** — `src/db.py`, the repository factory,
`tests/conftest.py` or `app/main.py` — gets a stratified sample of every area
from CI on the PR without asking, and the full suite in the merge queue.
Locally, run the smoke lane and the tests that name what you changed, and push.

#### What CI runs, per event

`ci.yml`'s `decide` job (`scripts/ci/ci_scope.py`) picks one of four scopes:

| Event | Scope |
|---|---|
| `pull_request`, ready (`opened`, `synchronize`, `reopened`, `labeled`, `ready_for_review`) | **impacted** — the smoke set plus the test files `scripts/dev/impacted_tests.py` selects for the diff. They are sharded by `.test_durations` into as few `test-shard` / `test-pg` jobs as keep each job no longer than a full-suite shard; a suite with nothing selected skips its job. A diff no test file names runs the smoke set alone. `Web` runs only when `web/`, `tests/snapshots/openapi.json`, `tests/snapshots/chat_frames.json` or a file outside `web/` that a web source names by a relative path (an imported JSON or stylesheet; `web_reads_outside` in `scripts/ci/ci_scope.py` reads them from the sources) changed; `docker-build` runs only when the diff touches a path inside the Docker build context (not excluded by `.dockerignore`; `scripts/ci/ci_scope.py` applies its patterns) or `Dockerfile`, `docker-compose.ci.yml`, `scripts/smoke-test.sh` or `ci.yml`, and reads layer cache from `ghcr.io/<repo>:stable`; a skipped `docker-build` is a pass for the required check, and the merge queue always runs it. `cli-wheel-clean-install`, `lock-check`, `ruff`, `lint` and `agent-rules` always run. **Never the full suite.** When the selector cannot target the diff — a merge magnet, a selection over 25% of the recorded runtime, a changed path outside `src/ app/ cli/ connectors/ services/ scripts/ tests/ web/ docs/c4/` and the C4 figures `docs/diagrams/agnes-c4-*` (workflows, `migrations/`, `config/`, `pyproject.toml`, root files), or a markdown file runtime code reads — the scope is **sample**: the smoke set, the test files the diff changed, and a stratified sample of about 30% of the recorded runtime of every area the diff touches. An area is the first word of a test file's name (`test_chat_*.py` → `chat`, across `tests/` and `tests/db_pg/`) or a connector's directory; a changed path touches the areas its path words name, and a merge magnet or a path that names no area touches all of them. Within an area, files are ordered by a hash of the head SHA and the path, so a re-run selects the same set and the next push a different one. Only an unclassifiable diff (a SHA or `git` failure, unreadable `.test_durations`) runs the full suite. The **`full-ci`** label is the one explicit human opt-in to the full suite on a PR; adding it re-runs CI. A markdown-only diff takes the docs lane. With the repository variable **`PR_FULL_SUITE=queue-only`** nothing but that label runs the full suite on a pull request: see *The full suite on pull requests* below. |
| `pull_request`, draft | **the light lane** — `scripts/ci/draft_lane.py` drops every test shard and the `Web` checks, so a draft runs `lint`, `ruff`, `lock-check`, `agent-rules`, `suite-cost`, the `guards` lane and the markdown lane, with no `test-shard`, `test-pg`, `docker-build` or `cli-wheel-clean-install`; `frontend-gates.yml` runs no gate on a draft either. Run the smoke lane and, for `web/`, `pnpm --dir web check` locally while the PR is a draft. Marking the PR ready runs the full pull-request lane and the frontend gates (`ready_for_review` is a trigger of both), and the `full-ci` label opts a draft into the full suite. A draft can never enter the merge queue, so the skipped `docker-build` required check costs nothing; the queue runs everything. |
| `merge_group` | **full** (or the docs lane for a markdown-only entry) — the merge queue tests everything before it lands, so a test the PR's impacted lane or sample skipped still gates the merge. With the repository variable `MERGE_QUEUE_SCOPE=selected` the entry instead runs the coverage selector's selection of its own diff (the selection a PR gets under `PR_SELECTION=coverage`; a full-suite trigger still runs everything), a failing selected test is re-run on the queue's base commit by `base-recheck` (at most 10 tests, 12 minutes) and ejects the entry unless it fails there too, and about 10% of entries (a hash of the head SHA; `MERGE_QUEUE_CQ_PLUS_PERCENT`) also run the full suite in the non-blocking `cq-plus-shard` / `cq-plus-pg` jobs. Unset, or any other value, keeps the full suite. See `docs/RELEASING.md` → *The merge queue's test set*. |
| `push` to `main`, `integration`, `feature/**`; `schedule`; `workflow_dispatch` | **full**; a push to `main` that the merge queue already passed is not re-tested (under `MERGE_QUEUE_SCOPE=selected` that queue run was a selection, so the full suite on `main` is the post-merge run). |

The full scope is 10 `test-shard` and 10 `test-pg` jobs (`MAIN_SHARDS` and `PG_SHARDS` in `ci.yml`'s `decide` job are the one place the counts live), both packed whole-file
by `scripts/ci/shard_files.py` on `.test_durations` (largest unit first onto the
least-loaded job), so stale durations shift load between shards instead of
piling new tests onto the last one. A file heavier than a quarter of a shard's
average load is cut into `<path>#<k>/<n>` chunks packed independently; the root
`conftest.py` keeps the tests a chunk owns, and a test with no recorded
duration is placed by `crc32(nodeid)`, so every test still runs exactly once. The required checks are `test` (which
aggregates every job above and treats a job its scope did not need as
"skipped", not failed) and `docker-build`; shard counts change job names like
`test-pg (21)`, never a required check.

The weights the shards pack with come from the merge queue's own runs.
`shard-weights.yml` runs daily on `main`: `scripts/ci/queue_durations.py` reads
the JUnit reports of the three newest green merge-queue runs that ran the full
suite and publishes each test's median time as the `shard-weights` artifact.
`decide` takes the newest artifact that is at most 14 days old (repository
variable `SHARD_WEIGHTS_MAX_AGE_DAYS`), and every `test-shard` and `test-pg` job
of the run fetches that same file and checks its SHA-256, because jobs that
packed with different weights would skip or repeat tests. With no usable
artifact, or with the repository variable `SHARD_WEIGHTS=committed`, the jobs
pack with the committed `.test_durations`. That file still feeds the local
lanes, the shard sizing of a pull request's selection and
`scripts/ci/suite_cpu_ratchet.py`. To refresh it, download the `shard-weights`
artifact of the latest `Shard weights` run, copy it over `.test_durations` and
open a pull request; Devin skips a diff of that size, so it needs a person's
approval.

**A PR that gets no CI is not reviewable, whatever it targets.** `ci.yml`'s
`pull_request` trigger runs only for PRs into `main` and `integration` — the
filter was removed once (67c80b378) and deliberately re-added (ce4f16cb2) to
keep the suite off PRs into a stack base such as `mf/semantic-layer-v0`. So a
PR into a stack base or a `claude/*` branch gets **no workflow run at all**
and shows a **green rollup that asserted nothing**, which reads exactly like a
passing run. Stack work that needs CI targets `integration`, or lives on a
`feature/**` branch (the `push` trigger covers those). When you check a PR's
status, confirm the check NAMES are present (`decide`, `test`, and the
`test-shard (N)` / `test-pg (N)` jobs its scope asked for) — "no red" is not
the same as "tested". Stack bases are
also unprotected, so `gh pr merge --auto` on one merges immediately rather
than waiting for anything.


### Flaky-test quarantine

A test that fails without a code change ejects merge-queue entries and hides real
reds. Quarantine keeps it running and visible without letting it gate.

- **Where:** `tests/quarantine.json`. `default_owner` is the one place that names
  the CI owner (today `jhvlk-keb`); `.github/CODEOWNERS` lists the same handle for
  the CI paths and `tests/test_quarantine.py` fails when the two drift. An entry
  carries `test` (a file or node id), `reason`, `added`, `expires`, `issue` and an
  optional `owner`. A vitest entry names the test as vitest prints it, from the
  repository root: `web/src/x.test.tsx > describe > test`; a file or a describe
  block quarantines everything under it.
- **What it does:** in `pull_request` and `merge_group` runs the root `conftest.py`
  registers `scripts/ci/quarantine.py`. A quarantined test still runs; a failure
  is reported as an xfail (`wasxfail` starts with `quarantined`), does not fail the
  job and does not trigger a rerun, and every quarantined test is listed in the
  pytest output and the job's step summary. In the nightly, on push to `main` and
  locally it runs as a normal test; `--quarantine` opts a local run in. A
  quarantined vitest test is skipped in the same runs (`web/src/test-quarantine.ts`,
  the reason shows on the skipped line); `AGNES_QUARANTINE=1` opts a local run in.
- **When to quarantine:** only a test shown flaky by evidence (it failed and passed
  on the same commit, in logs you link in the issue) and whose fix is not in the
  current PR. A test that is red every time is broken: fix or revert, never quarantine.
- **Who adds an entry:** `.github/workflows/quarantine-update.yml` runs every weekday
  morning. `scripts/ci/flaky_evidence.py` flags a pytest or vitest test that failed and
  then passed on the same commit in at least `QUARANTINE_MIN_EVENTS` (2) distinct `ci.yml`
  runs within `QUARANTINE_WINDOW_DAYS` (14): a pass on pytest's rerun in the merge queue
  (the run's rerun annotation), or a failed attempt of a `pull_request` run whose re-run
  passed (the test named in the failed attempt's job log). For each flagged test that is not
  listed yet and still exists it opens a Linear ticket assigned to the owner and one pull
  request (`bot/quarantine/<date>`) adding the entries; the owner reviews it through
  CODEOWNERS. While one such PR is open the next run adds nothing. A "pass" inferred from
  another run of the same commit does not count: that run may never have selected the test.
  The evidence read on earlier days is kept in the Actions cache, so a run reads only the
  new runs. Playwright tests and failures the log names no test for (a crash, a timeout)
  are not flagged. It runs as a dry run until the
  repository variable `QUARANTINE_UPDATE_LIVE` is `true`. A live run needs a GitHub App
  (`QUARANTINE_APP_CLIENT_ID`, `QUARANTINE_APP_PRIVATE_KEY`; Contents and Pull requests
  write) so the PR gets CI, and a Linear OAuth app with the client-credentials grant
  (`QUARANTINE_LINEAR_CLIENT_ID`, `QUARANTINE_LINEAR_CLIENT_SECRET`) plus the target
  `QUARANTINE_LINEAR_TEAM_ID`, `QUARANTINE_LINEAR_PROJECT_ID` and
  `QUARANTINE_LINEAR_ASSIGNEE_ID`; without them it stops with an error. A person may still
  add an entry by hand; `issue` is the Linear ticket (`TEAG-123` or its URL).
- **Expiry:** at most 30 days; an entry without `expires` gets `added` plus 14 days. An expired entry stops quarantining
  (the test gates again); it does not fail anyone's CI. The same workflow comments once on
  the entry's Linear ticket, which notifies its assignee, until the test is fixed and the
  entry removed, or the entry is renewed with a new reason.
- **Who fixes:** the CI owner triages the linked ticket and assigns it; the guard
  refuses an entry with no linked ticket, and closing the ticket is the owner's cue to remove the entry.
  A quarantine hides only failures in the test call, not fixture errors, so a test whose
  flakes are setup or teardown errors still gates and needs its fixture fixed.
  How to fix one: the `agnes-flaky-tests` skill; its PR removes the entry and closes the ticket.
- **vitest:** covered like pytest: the daily workflow reads vitest failures from the job
  logs, and an entry has the same format, owner and expiry; a quarantined vitest test is
  skipped rather than run, since vitest cannot turn a failure into a non-gating result.
## Sync-map

Surfaces that must change together — and that CI does **not** fully guard. When
you touch the left column, update the middle column **in the same change**. Each
review finding cites two `file:line`: where the change landed, and where the
mirror is missing.

| Change | Mirror surface that MUST update | Severity | CI guard? |
|---|---|---|---|
| An agent creates or updates a PR body | `## Ticket` contains the Linear ticket link or, in the same section, `No ticket — <specific reason for the exception>`; before creation, a missing or ambiguous ticket is explicitly resolved with the user, and a missing ticket without a justified exception must be created first. Full rule: [PR ticket requirement](#pr-ticket-requirement) | BLOCKING | none — review only; `.github/pull_request_template.md` provides the required field |
| Method on an EXISTING (frozen pre-A3) `src/repositories/X.py` pair | sibling in `src/repositories/X_pg.py` | BLOCKING | partial |
| New app-state repo (PG-first ratchet, A3 — DuckDB app-state is frozen) | `src/repositories/<name>_pg.py` ONLY, registered `PG`-only in the `_REGISTRY` factory table — no DuckDB module, no DuckDB `_REGISTRY` entry | BLOCKING | `tests/test_repository_registry.py` + `tests/test_repository_registry_pg_first_ratchet.py` + `tests/db_pg/test_repo_module_pg_first_ratchet.py` (all static) |
| New callsite reading app-state | go through a `*_repo()` factory fn — never direct repo instantiation or raw `get_system_db()` | BLOCKING | `tests/test_backend_split_guard.py` (static) + `tests/db_pg/_parity_sweep_util.py` (dynamic: every parameter-free route answers the same status on both backends and never a raw 500; PG-only routes use the documented `_PG_ONLY_ROUTE_EXEMPTIONS` mechanism, not a bare skip) |
| New repo method on an EXISTING (frozen pre-A3) pair | extend the matching `tests/db_pg/test_<cluster>_contract.py` | BLOCKING | partial |
| New schema change (A3 — DuckDB ladder frozen) | Alembic revision ONLY (`migrations/versions/`), made with `python3 scripts/dev/new_migration.py <slug>` (id `YYMMDD_<slug>`, never renamed; `down_revision` is every head of your tree; it also creates the empty `migrations/shipped/<revision_id>` marker) + `src/db_pg.py` `Base.metadata` — several heads are normal and order is written only in `down_revision`, never `depends_on`; a revision a branch already deploys from keeps its id and parents ([`docs/migrations.md` → *A revision on more than one branch*](docs/migrations.md#a-revision-on-more-than-one-branch): cherry-picks, side-branch merges, red checks); no `_vN_to_v(N+1)` step in `src/db.py`; `SCHEMA_VERSION` must stay at `FROZEN_DUCKDB_SCHEMA_VERSION` | BLOCKING | `tests/test_alembic_revision_ratchet.py` (markers, single root, dated ids, no `depends_on` or redundant parent) + `tests/db_pg/test_alembic_head_order.py` (heads commute); `scripts/verify_syncmap.py` (`migration-reparented`); `tests/test_db_schema_version_frozen.py` (freeze) — `tests/test_db_schema_version.py` remains the integration gate for the frozen ladder's pre-A3 steps |
| `SCHEMA_VERSION` bump in `src/db.py` | the version stated in `docs/runbooks/wal-recovery.md` — it is what an operator compares a recovered database against, so a stale one sends them to restore a database the binary would reject | BLOCKING | `tests/test_runbook_wal_recovery.py` |
| New `ResourceType` enum value | `ResourceTypeSpec` in `app/resource_types.py` `RESOURCE_TYPES` | BLOCKING | `scripts/verify_syncmap.py` (full sweep) |
| New entity-scoped endpoint | `Depends(require_admin)` or `require_resource_access(...)` from `app/auth/access.py` | BLOCKING | `tests/test_route_auth_guard.py` (proves *some* auth) + `scripts/verify_syncmap.py` (WARN on authn-only entity routes) |
| New REST `/api/*` endpoint | a CLI command + an MCP tool that reach it (see "API coverage" below) | BLOCKING | `tests/test_documentation_api_triple_surface.py` (triple-surface ratchet) + `tests/test_api_docs_coverage.py` (docs) |
| New `POST`/`PUT`/`PATCH`/`DELETE` HTTP route | declare its audit posture in `src/audit_posture.py`'s `POSTURE` dict — a real cataloged action from `src/audit_events.py`, or `"exempt:<reason>"` using a reason from the closed `EXEMPT_REASONS` vocabulary. The declared action is what `AuditFallbackMiddleware` emits when the handler writes no row itself, so it must describe the domain effect (`prompt.delete`), not the HTTP shape. **There is no `"fallback"` value any more** | BLOCKING | `tests/test_audit_route_posture.py` + `tests/test_audit_declared_actions.py` |
| New `GET` or WebSocket route | declare it in `READ_POSTURE` / `WS_POSTURE` the same way. A read gets a real action when it returns data content, secrets/tokens, another user's data, or the audit trail itself; everything else is `"exempt:<reason>"` | BLOCKING | `tests/test_audit_read_posture.py` |
| New worker job kind (`register_kind(JobKind(name=...))` in `app/worker/kinds.py`) | an entry in `src/audit_posture.py`'s `JOB_POSTURE` dict — the generic `job.run` when the handler writes no `log_safe` row of its own, a more specific cataloged action when it does | BLOCKING | `tests/test_audit_nonhttp_posture.py::test_every_job_kind_declares_posture` |
| New read of a table the Brain loop writes (`GATED_TABLES` in `src/brain_testing/tagged_tables.py`), or a new table the loop writes | the read skips hidden test data: a `MemoryReader` clause, `visible(table)`, or `visible_sql(alias)` with `with_run(params)` in raw SQL; a new table gets `TestRunTagged`, an Alembic revision and a place in `TAGGED_TABLES` (children first), and a raw `INSERT` writes `stamp_value()` — see `.claude/rules/brain.md` → *Hidden test data* | BLOCKING | `tests/brain_testing/test_hidden_test_data.py` (schema, raw SQL literals, raw inserts) + the autouse guard in `tests/conftest.py` (every SQL statement a test runs) |
| New surface emitting a claim, quote, or claim-derived attr (search result, chat answer, export, digest, …) | read through `src/repositories/facts_pg.py`'s visibility helpers (`_visibility_predicate`/`_audience_context`) — a PR adding one without touching that module is a blocking review finding | BLOCKING | partial (`tests/db_pg/test_facts_read_pg.py`, `tests/db_pg/test_facts_audience.py` pin the helpers' own behavior; no static ratchet catches a new caller that bypasses them) |
| New code that reads a semantic model's content (`document_json`) — a reader surface, an export, a cache, a projection | read it through `src/semantic/effective.py` (`effective_rows`/`effective_row`, or `effective_scope_documents` at sync) so readers get the effective document with its active semantic annotations; a deliberate read of the stored document (bookkeeping, pruning, an annotation's own base text) is listed in `RAW_READERS` with its reason | BLOCKING | `tests/test_semantic_effective_reads.py` (static) |
| New audit action string | an entry in `src/audit_events.py`'s `CATALOG` (or a prefix in `DYNAMIC_ACTION_PREFIXES`), and the write goes through `src.audit_helpers.log_safe` — never `audit_repo().log()` directly outside the repo layer | BLOCKING | `tests/test_audit_catalog.py` |
| Operator-facing text: a switch description, an audit catalog description, a `/admin/server-config` hint | no internal issue number (`#1234`), tracker id (`TEAG-…`, `TCRD-…`, `UT-…`) or Linear/GitHub issue link — it means nothing on a customer's instance; the reference goes in the PR description | BLOCKING | `tests/test_user_visible_text_has_no_tracker_refs.py` (OpenAPI docstrings and runtime error strings: review only) |
| User-visible behavior change | a CHANGELOG fragment `changelog.d/<slug>.md` (not demanded on a `proto/*` prototype branch, which is never merged; format: `changelog.d/README.md`) — never an inline `[Unreleased]` bullet, never a version bump; the dedicated cut PR folds the fragments in, see `docs/RELEASING.md` | BLOCKING | `scripts/verify_syncmap.py` (skipped on a release-cut) + `tests/test_changelog_integrity.py` (fragment shape, fold rehearsal, no inline bullets) |
| A merge that touches `CHANGELOG.md` (esp. merging `main` into a long-lived branch) | the released region stays byte-identical — your bullet belongs in a `changelog.d/` fragment, never inside a shipped section. The baseline is `pyproject.toml`'s `[tool.agnes] released_changelog_sha256`, re-stamped only by a real cut; `--rebaseline` is for a deliberate, reviewed edit to shipped notes, not for clearing the guard | BLOCKING | `tests/test_changelog_integrity.py::test_released_region_matches_the_stored_checksum` |
| A new column in a view the ops export reads (`ops_*` in `migrations/versions/`), a changed meaning of an exported column, or a new table in `src/ops_export/rows.py` | the person was asked whether it goes to telemetry ([Telemetry export](#telemetry-export--ask-before-a-column-or-table-is-exported)); for a yes, a fleet PR adds it to `ops_export_schema.py` in `keboola/agnes-fleet` and this PR names it and the **Ops export tables** run; for a no, the PR says so | BLOCKING | none — review only |
| New connector extractor | `_meta` table contract (`table_name, description, rows, size_bytes, extracted_at, query_mode`); see `connectors/keboola/extractor.py` as canonical example | BLOCKING | partial |
| `query_mode='remote'` table | `_remote_attach` row in `extract.duckdb` when the table is served through a DuckDB ATTACH view; an engine that ships each statement to the upstream (dispatched by `src/remote_engines.py`, e.g. Databricks) writes it only for its optional ATTACH | BLOCKING | `scripts/verify_syncmap.py` (connector must mention `_remote_attach`) |
| New or changed parquet-writing module outside `connectors/*/extractor.py` (a connector's transform/incremental/parquet-io module, or `src/ingest/tabular.py`) | (a) publish through `src/parquet_publish.py`'s atomic-publish protocol (`atomic_publish`, or `claim_publish_temp` + `atomic_publish_finalize`, with `discard_publish_temp` on every failure exit, for a write too spread out to nest in one `with`) — never a direct `pq.write_table`/`df.to_parquet`/DuckDB `COPY … TO … (FORMAT PARQUET)` onto the destination, because the orchestrator's MD5 hasher, a master DuckDB view's glob, and `agnes pull` all treat that path as already-complete and will hash/serve/ship it mid-write; (b) stay matched by the architecture-gate globs in `.claude/agents/agnes-reviewer-architecture.md` and the routing table in `.claude/commands/agnes-review.md`, so `agnes-reviewer-architecture` actually fires on it | BLOCKING | `tests/test_review_gate_coverage.py` (census of parquet-write call shapes ⊆ gate globs) |
| Change to WHICH parquet layout wins for a table — the flat `data/<table>.parquet` or the sibling `data/<table>/` partition directory | change the ONE shared comparator, `src/parquet_publish.py`'s `partition_dir_supersedes_flat` (the fresher layout wins: any part with mtime `>=` the flat file's, so a tie goes to the directory), never a rule restated at a call site. Every precedence site must keep routing through it: `src/orchestrator.py`'s `_update_sync_state` (what the manifest advertises, i.e. what `agnes pull` ships) and `app/utils.py`'s `resolve_local_parquet_glob` + `local_parquet_size_bytes` + `resolve_local_layout_target` (what `/api/v2/schema`, `/api/v2/scan`, `/api/v2/sample`, the catalog and the profiler read). A second copy of the verdict makes the manifest and the read surfaces serve DIFFERENT data with nothing to say so — the failure mode #1339 was filed for, in a new direction. Only the LOSING flat sibling is ever reclaimed (`retire_superseded_parquet`), and only when the directory won; in the mirror direction nothing is deleted | BLOCKING | partial (`tests/test_parquet_retire_superseded.py` pins the comparator; `tests/test_orchestrator_sync_state_hash.py` + `tests/test_utils_parquet_layout_collision.py` pin each site in both directions; nothing statically proves a new site calls it) |
| New function-scoped test fixture needing a FastAPI app | request the session-shared `shared_app` (or `seeded_app`) — never call `create_app()` per test (~430 ms each) | BLOCKING | `tests/test_shared_app_contract.py` |
| New web page | React: a `web/src/routes/` file that is exactly one `web/src/patterns/` archetype, a `web/pages/<page>.json` route record, slots from `web/src/patterns/README.md`, no `stylesheets` entry | BLOCKING | `web/src/patterns/archetype-guard.test.ts` + `web/src/design-system-baseline.test.ts` |
| New or renamed pattern component exported from `web/src/patterns/` | its row in the pattern catalogue `web/src/patterns/README.md` and its story | BLOCKING | `web/src/patterns/catalogue-coverage.test.ts` + `stories-coverage.test.ts` |
| A UI change under `web/src/`, `app/web/templates/` or `app/web/static/` | built from the catalogue `web/src/patterns/README.md` and the rules in `.claude/rules/frontend-patterns.md`, `frontend-decisions.md` and `ux-principles.md`: one archetype per page, no local one-off for a need a pattern covers, shared status mark and time formatter, `@keboola/design` components as shipped, tokens not literals, empty/loading/failed states, plain copy; a need no pattern covers is composed in the feature or extends the nearest pattern, and a new pattern needs the person's approval (`frontend-patterns.md` → *When nothing fits*) | BLOCKING for a written rule, advisory for a principle to register | partial — the guards under `web/src/patterns/`; the rest by `agnes-reviewer-ui`, which `scripts/dev/ui_review_gate.py` requires before a Claude Code or Codex turn that changed UI files ends; seen in the running app state by state through the UI-change flow (`scripts/dev/ui_flow.py`, `.claude/skills/agnes-ui-flow/SKILL.md`), which `gh pr ready` waits for |
| A template or JS string that renders a cover `<img>` for a grid card or page hero | carries the perf contract for its layout: a grid card (`width:100%` of its column) carries `loading="lazy" decoding="async" width height srcset sizes`; a page hero (fixed-size tile) is eager with `fetchpriority="high"`, never lazy, fetches the fixed 480-px variant directly, and never carries a srcset. Exempt: an external (non-mirrored) cover URL never gets a srcset — there's no `?w=` variant to request for it; a one-off admin upload preview/thumbnail (e.g. `admin_corporate_memory.html`'s `onCoverFilePickedCmd`) isn't a repeated card layout and carries none of this contract | BLOCKING | `tests/test_cover_image_perf_contract.py` (partial — the JS string sites aren't pinned by tests) |
| New/renamed/removed user-facing web page or admin-nav entry | the chat agent's web-UI guide `app/initial_workspace_default/.claude/skills/agnes-web-guide/` — add/update/remove the page's entry so the agent describes the same product the user sees | BLOCKING | `tests/test_web_guide_skill_sync.py` (both directions: unmentioned live page, mentioned dead path) |
| A change a user can see — a page, label, button, CLI command or flag, default, or who may do what — that a page in `app/user_docs/` describes | the page itself, in the same PR: those are the user documentation served at `/documentation` on every instance and the text the chat agent answers "how do I…?" from, so a stale page is repeated to users as fact. A new user-facing feature adds or extends a page; one behind a switch declares `requires:`. Rules: [`docs/user-documentation.md`](docs/user-documentation.md) | BLOCKING | partial — `tests/test_user_docs.py` fails a link to a page that no longer exists, a direction by screen position, or an unknown placeholder; whether the prose is still TRUE is review only |
| A new, renamed or redefined domain term a user, admin or API caller sees — an entity or concept name in a payload field, CLI verb, MCP tool, UI label, config key or doc heading | `GLOSSARY.md`, in the same PR, following the `agnes-domain-language` skill (`.claude/skills/agnes-domain-language/`): the canonical term, a one-to-two-sentence definition with no implementation detail, and the synonyms to avoid. A word already on an _Avoid_ list never enters user-visible text | BLOCKING | none — review only (`agnes-reviewer-rules` §11) |
| New/changed CLI or MCP read/find command | command-UX standard (`.claude/skills/agnes-conventions/references/command-ux.md`): default scope = auto/everywhere, origin labeled, `--scope` (never a new boolean scope flag), positional term + `--limit` + `--json`, "not found" hints the next step | BLOCKING | `scripts/verify_syncmap.py` (new boolean scope flag only — the rest is review) |
| New or changed CLI command or group (`cli/commands/`) | help text per the command-UX standard (`.claude/skills/agnes-conventions/references/command-ux.md` → "Help text"): a one-line summary of at most 80 characters ending with a period, in the user's language (no API paths, spec references, backticks or internal words); details in later paragraphs; a group past 12 visible subcommands split into `rich_help_panel` sections; no Rich markup in command or option help (a literal bracket is written `\[`). Older violations are frozen in `tests/snapshots/cli_help_violations.txt`, which only shrinks | BLOCKING | `tests/test_cli_help_panels.py` (whole command tree via `scripts/cli_help_lint.py`; wording quality beyond the rules is review) |
| A float parameter of a CLI command | `parser=FiniteFloat(...)` from `cli/lib/numbers.py`, so `nan` and `inf` are refused while the arguments are parsed; never a float slot in a tuple ([`command-ux.md`](.claude/skills/agnes-conventions/references/command-ux.md#bad-input-is-a-usage-error-never-an-internal-error)) | BLOCKING | `tests/test_cli_finite_numbers.py` (whole command tree) |
| A CLI or MCP command printing a server response with hidden, omitted, skipped or truncated fields | a CLI command shows those fields in human output and keeps them in `--json` where its shape has room (on stderr when `--json` is a bare array); an MCP tool keeps them in its structured result ([`command-ux.md`](.claude/skills/agnes-conventions/references/command-ux.md#show-what-the-server-left-out)) | BLOCKING | none — review only ([`REVIEW.md` §4](REVIEW.md#4-paved-paths)) |
| New or changed artifact asset surface: `src/artifacts/assets.py`, `src/artifacts/asset_refs.py`, `app/artifacts/asset_delivery.py`, `app/api/artifact_assets.py`, `src/repositories/artifact_assets_pg.py`, `cli/commands/artifact_asset.py`, the `artifact_asset_*` MCP tools, `ObjectStore.iter_range` | every mutating asset call rechecks edit authority inside its own transaction after the artifact row lock (the `guard` argument), and the lock order is artifact row then asset row (ref inserts and GC claims alike); extraction and rewriting of `agnes-asset:` markers share the one scanner in `asset_refs.py`; every reader asset request rechecks access, password epoch, bin, view-as and the reference, and every refusal is the same empty `404`; REST, `agnes artifact asset`, the MCP tools, `docs/api-reference.md` and `app/user_docs/artifact-assets.md` change together (upload stays CLI only); a new asset object key keeps the generation in the key and stays under `artifacts/{id}/assets/` so reconcile skips it and `gc_assets` owns its cleanup; `iter_range` changes touch the s3, gcs and local stores together with `tests/artifacts/test_object_store_contract.py` | BLOCKING | `tests/db_pg/test_artifact_assets_pg.py` + `tests/db_pg/test_artifact_assets_reader_pg.py` + `tests/artifacts/test_object_store_contract.py` + `tests/test_documentation_api_triple_surface.py` |
| New import in `cli/**/*.py` | Typer's own API, never the standalone `click` package: Typer 0.26 and later vendors click and a wheel install gets the newest Typer, so `click.Choice`, `click.Option` or `except click.exceptions.Exit` silently stop matching. Use `typer.Exit`, `typer.Abort`, `typer.BadParameter`, `typer.prompt`, and a StrEnum or Enum annotation for a fixed-value option (`cli/commands/data_apps.py`) | BLOCKING | `scripts/verify_syncmap.py` (added `import click` / `from click` lines under `cli/`) |
| Changed `--json` output of a CLI command the macOS desktop runs (`clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift`), or of the `app/api/*` route it relays; or a change to what a desktop parser reads | the call's contract in `tests/fixtures/desktop_cli/manifest.json` — the JSON paths the parser reads, each with its type and whether it is required — stays true of the output; removing, renaming or retyping a listed field is a breaking change fixed in the same PR in the CLI or in the Swift parser and its contract. Adding fields and changing text never touch it. A parser that starts reading a new field adds it to the contract; a new desktop call adds a contract, a manifest entry and its row in `DesktopCLIContract.calls`; a new producer file joins the `desktop CLI contract` rule in `scripts/ci/selection_rules.json`. Samples are refreshed only on purpose (`AGNES_REGEN_GOLDENS=1 pytest tests/db_pg/test_desktop_cli_goldens.py`) | BLOCKING | `tests/db_pg/test_desktop_cli_goldens.py` (the real CLI against the real app, every contract; selected on the PR for every producer by the `desktop CLI contract` rule) + `clients/macos/Tests/AgnesDesktopTests/DesktopCLIGoldenTests.swift` (every sample through the production client with its argv; a sample stripped to the contract decodes to the same model; every required field changes the decode when removed) |
| API change that refreshes `tests/snapshots/openapi.json` | `web/src/api/schema.d.ts`, which is GENERATED from that snapshot — `make update-openapi-snapshot` regenerates both, or `pnpm --dir web gen:api` on its own. A snapshot refreshed alone lands on `main` already drifted, and CI's `web` job then fails on the merge-queue build of the NEXT, unrelated PR | BLOCKING | `scripts/verify_syncmap.py` (the two paths must move together in one diff) + the `web` job's generated-files guard in `.github/workflows/ci.yml` (exact, but only once the tree is merged) |
| New MCP foundation tool | defined in `app/api/mcp/foundation_tools.py` + name appended to `FOUNDATION_TOOL_NAMES` — never hand-added to a single transport module | BLOCKING | `tests/test_mcp_tool_parity.py` |
| New local client adapter (a coding client Agnes converges on a user's machine, next to Claude Code and Codex) | a `ClientDef` in `src/clients.py` `CLIENTS` + `cli/clients/<id>.py` registered in `cli/clients/__init__.py` + shim-based contract tests (model: `tests/test_client_codex.py`) + its row in the `docs/clients.md` capability table + a `scripts/dev/codex_compat_probe.py`-style probe of the real client | BLOCKING | `tests/test_clients_docs.py` (table vs `CLIENTS`) + `tests/test_client_adapter_boundary.py` + `tests/test_clients_registry.py` |
| New Access Adapter (a Merchant whose prepaid access an agent can buy) | the adapter in `src/wallet/access_adapters.py` `ADAPTERS` with its pinned purchase URL, extraction pointer, MCP endpoint, balance URL and tool allowlist + its foundation tools in `app/api/mcp/foundation_tools.py` and its runtime tools in every agent runtime + the approval classification of each tool name + captured fixtures + `docs/on-prem-deployment.md` Appendix A row for its hosts + `app/user_docs/purchased-access.md` | BLOCKING | none — review only |
| New dependency on a cloud provider's own service (Secret Manager, a native GCS/S3/Blob client, a managed queue, Cloud Logging, KMS, the metadata server, a `google.cloud.*`/`boto3`/`azure.*` import outside `connectors/`) | explicit approval before it is written, and the PR body states the on-prem outcome: the same code path through a portable seam (the default), an on-prem alternative behind the same interface, or deliberately unavailable on-prem with a clean failure and a row in `docs/on-prem-deployment.md` Appendix B. A new outbound destination adds a row to Appendix A. Full rule: [Cloud-agnostic by default — on-prem parity](#cloud-agnostic-by-default--on-prem-parity) | BLOCKING | none — review only |
| New or bumped container image reference — a compose `image:` or `${VAR:-default}` fallback, a Terraform variable default, a startup or host script, a `FROM` line, a workflow, an image the app pulls at runtime | the reference points at a private Keboola registry (`agnes-upstream`, `agnes-releases`, another private Keboola Artifact Registry repository, or a private GitHub package listed in [`docs/container-images.md`](docs/container-images.md#the-registries)), and the PR body names the mechanism that makes that version available there (preferred: a keboola/agnes-fleet release or platform manifest); a manual copy only with recorded approval and a row in [`docs/container-images.md`](docs/container-images.md) | BLOCKING | none — review only |
| New process, datastore or outside system; a new call between components, or from a component to a datastore or an outside system | a container (`docs/c4/l2/containers.dsl`), a software system (`docs/c4/model/external-systems.dsl`) or a relationship (`docs/c4/l3/<container>/relationships.dsl`) in the same PR, then `python3 scripts/c4.py generate` | BLOCKING for a process, datastore or outside system; advisory for a relationship | none — review only (`REVIEW.md` §5, `agnes-reviewer-rules` §12; `tests/test_c4_model.py` keeps the model itself sound) |
| Synchronous work added to async code of a uvicorn server process (`app`, `api`, `gateway`, `worker`) — an `async def` route, a dependency, middleware, a lifespan hook or a background coroutine | a synchronous wait is always offloaded and CPU work that can exceed 10 ms on production-size input is offloaded (a worker thread, or a subprocess for work that holds the GIL), and the PR description lists what the move changes ([Keep the event loop free](#keep-the-event-loop-free)) | BLOCKING | partial — `scripts/verify_syncmap.py` (direct `*_repo()` calls in some new or re-declared async routes; a warning on added lines that call a repository, a known synchronous wait or a same-module helper that makes one), `tests/test_event_loop_offload_guard.py` and targeted regression tests (named paths); the rest is review only |
| Any added or changed code line, in any language, tests included | no comment, `TODO`/`FIXME` or commented-out code — the why goes in the PR description. Runtime-consumed docstrings (FastAPI route/model, MCP tool, Typer/Click command) and tool directives (`# noqa`, `# type: ignore[...]`) are not comments. Full rule: [No comments in code](#no-comments-in-code) | BLOCKING | none — review only |
| New configuration value or secret | a setting is an `instance.yaml` key read with `get_value(...)` on every call and editable in `/admin/server-config`; a secret is a `system_secrets` vault row (`<feature>/<name>`) read on every call and set through a write-only admin endpoint — never a new env var, Terraform variable, Secret Manager entry, `${VAR}` reference or `*_env` field, and never read once at import or in `create_app()`. Only tier-0 bootstrap values are exempt, and the PR says why; so is a first-boot seed input of the instance module that meets the predicate in [`REVIEW.md` §3](REVIEW.md#3-configuration-values-and-secrets-are-runtime-resolved): an existing setting, written into the `instance.yaml` overlay only while that file is absent, no `.env` line, its key listed as `first-boot-seed` in the config ownership map. Full rule: [`docs/CONFIGURATION.md` → *Adding a configuration value or secret*](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret) | BLOCKING | none — review only |
| A new entry point to an account, credential or access policy, or a change to one | every other entry point calls the same policy function, and the PR lists the callers found with `git grep`. Full rule: [One policy, one function](#existing-code-is-not-precedent) | BLOCKING | none — review only (`REVIEW.md` §4, §11) |
| A new or changed derived credential (issuer, redemption, revocation, logout) | the credential stores its parent and its redemption path refuses it once the parent is revoked or deleted (expiry inheritance decided per kind), in one function per kind on REST, MCP and CLI alike. Full rule: [`security.md` §14](.claude/skills/agnes-conventions/references/security.md#14-every-credential-names-its-parent-and-dies-with-it) | BLOCKING | partly — per-kind regressions such as `tests/test_data_app_git_credential_parent_binding.py`; no sweep over every kind (`REVIEW.md` §11) |
| A `LIKE`/`ILIKE` (or SQLAlchemy `.like()`/`.ilike()`) whose pattern comes from a value | `starts_with(...)` for a case-sensitive prefix, or the literal value's `\`, `%`, `_` escaped and an `ESCAPE '\'` clause (a documented user pattern keeps its wildcards) ([`security.md` §17](.claude/skills/agnes-conventions/references/security.md#17-a-like-pattern-from-a-value-escapes-its-wildcards)) | BLOCKING | partial — `scripts/verify_syncmap.py` (`check_like_escape`, WARN on added lines without `ESCAPE`); review checks literal input is escaped and a documented user pattern keeps its wildcards |
| A new or changed error or refusal response | no exception text in the body, except a documented contract the security playbook keeps; one mapper shared with sibling routes, previews and dry runs; an invisible resource refused as missing unless `docs/RBAC.md` names the route as an intended exception (the catalog's `not_shared`). Full rule: [`security.md` §15](.claude/skills/agnes-conventions/references/security.md#15-error-and-refusal-bodies) | BLOCKING | none — review only (`REVIEW.md` §11) |
| Untrusted text reaching a Markdown plain-text preview, CLI output, a cookie, or a consumer of a fenced tool-output field | the sink rule in [`security.md` §16](.claude/skills/agnes-conventions/references/security.md#16-sinks-beyond-innerhtml) | BLOCKING | partly — `tests/test_document_read_fence_guard.py` sweeps the MCP and CLI document readers; the rest is review only (`REVIEW.md` §11) |
| A new or changed query on a table that grows with content (chunks, vectors, messages, audit, search) whose work can grow with the table | the PR shows its analyzed plan from a production-size local or staging copy (`EXPLAIN (ANALYZE, BUFFERS)` on Postgres, `EXPLAIN ANALYZE` on DuckDB); no avoidable work that grows with the table; index rechecks and rows the result needs stay a bounded volume within the statement's time budget; a write's plan comes from a disposable copy, or a rolled-back transaction only when every effect is transactional; a point lookup on a unique key, or an index access that stops after a small bounded number of entries (no deep `OFFSET`), needs none ([`repo-parity.md`](.claude/skills/agnes-conventions/references/repo-parity.md#query-cost-at-the-largest-instances-size)) | BLOCKING | none — review only ([`REVIEW.md` §12](REVIEW.md#12-defect-classes-a-test-database-hides)) |
| A new or changed cancel, stop, retry, revoke or similar action | with nothing to act on it changes no state and writes no domain record (the request's audit entry stays) and gives its documented response for that state (idle success, or a documented refusal); where the contract promises one record per action, racing calls claim it atomically | BLOCKING | none — review only ([`REVIEW.md` §12](REVIEW.md#12-defect-classes-a-test-database-hides)) |
| A change to a renderer whose output is hashed or signed and later verified against a stored value (not a cache validator) | every reader picks the renderer of the stored value's format for every stored shape: a stored format version, a frozen copy of the old renderer, or a migration that verifies each stored value against the old format before rewriting it ([`migration.md`](.claude/skills/agnes-conventions/references/migration.md#persisted-renderings-are-schema-too)) | BLOCKING | none — review only ([`REVIEW.md` §12](REVIEW.md#12-defect-classes-a-test-database-hides)) |
| An endpoint, tool or background task whose response or working set grows with data | a serialized-size cap (unless a documented uncapped mode is set) and a row cap for rows; truncation reported whenever output is cut, with a continuation while another page can be read; a streaming export or download keeps its format and instead bounds its working memory and concurrency and stops when the client disconnects; bounded background work. Full rule: [Bound what one request can cost](#bound-what-one-request-can-cost) | BLOCKING | none — review only |
| A capability needs staged enablement or rapid independent disablement; a new outbound destination, data export, paid external call or surface reachable without sign-in always needs an off control | Share one switch across the affected surfaces. For a new switch, add the registry entry (staged rollout: `purpose="rollout"`, `default=False`, `issue`, `introduced`; permanent emergency control: `purpose="kill"`, default on) and the RC flag-sweep entry (`SWEEP` or a reasoned `EXCLUDED_FROM_SWEEP` entry in `tests/remote/test_admin_config.py`). Verify both states. See [When a feature needs a rollout switch](#when-a-feature-needs-a-rollout-switch). | BLOCKING | `tests/test_switches.py` (registry fields and sweep entry) + review (operational reason and coverage) |
| New or moved test file under `tests/remote/` | its place in a shard of `tests/remote/shards.yaml`, which the release regression splits across parallel jobs; a file that writes server config or toggles a flag instance-wide goes in the exclusive shard. Its `domain:*` Linear label in `tests/remote/domains.yaml`, which routes its regressions to the owning domain: every test file needs a file or enclosing directory entry whose label is the domain that owns what the test checks (the meanings are in its `labels`; when no domain clearly owns it, `domain:shared`, the fallback), and `file::test_` prefixes optionally override it for single tests, `file::test_[<parameter>]` for one parametrization (the whole parameter id; for `ui/test_pages.py` the page, read the way `scripts/rc/summarize_junit.py` groups findings) (the longest match wins; at equal length the parametrization entry) | BLOCKING | `tests/test_rc_shards.py` (every collected test file belongs to exactly one shard; `python3 scripts/rc/shards.py check`), the same test (every test file has a domain, every entry of `tests/remote/domains.yaml` matches a collected test; `python3 scripts/rc/domains.py check`) |
| New user-visible switch (feature flag, theme, layout, mode) | an entry in `app.switches.SWITCHES` (see `docs/feature-flags.md`, "How to add a switch") — never a hand-rolled `os.environ.get(...)` / `get_value(...)` pair | BLOCKING | `tests/test_switches.py` (registry integrity) + `tests/test_admin_configure_api.py` (editable-section derivation) |
| A change to behaviour a `tests/remote/` test asserts: a route's status code, permission or payload, a CLI command or MCP tool the suite calls, a page it drives, a switch default or a seeded fixture's meaning (find the tests with `grep -rn '<route path, command or switch>' tests/remote`) | those tests updated in the same PR to assert the intended behaviour, so the daily release regression (`rc-regression.yml`) does not report the change as a regression. `tests/remote/known_issues.yaml` holds confirmed bugs only: an intended change never goes there, and a defect the change exposes but does not fix gets an entry naming its issue ([Adding a test to the suite](docs/RELEASING.md#adding-a-test-to-the-suite)) | BLOCKING | `scripts/verify_syncmap.py` WARN when the OpenAPI snapshot changes an operation whose path `tests/remote/` mentions and no `tests/remote/` file changed; a permission, default or CLI/MCP change behind an unchanged contract: review only ([`REVIEW.md` §7](REVIEW.md#7-tests-are-the-exception-not-the-default)) |
| A new or changed `SWEEP` entry in `tests/remote/test_admin_config.py` (a probe, `on_code`, `surface_needs_off`) | the PR shows that switch's sweep case passing against a local instance where the switch starts off as step 5 describes: its key absent from the admin overlay and `instance.yaml` when it defaults to off, or set to `false` in the admin overlay ([`docs/feature-flags.md`](docs/feature-flags.md), *How to add a switch*, step 5) | BLOCKING | none — review only ([`REVIEW.md` §6](REVIEW.md#6-verified-feature-delivery-and-operational-switches)) |
| Feature/fix PR | never a version bump, `server.json` edit, `CHANGELOG.md` edit, or `[Unreleased]` rename — the `release-cut`-labeled PR (`.github/workflows/daily-cut.yml`, dispatched with the calendar version) owns the cut, per `docs/RELEASING.md` | BLOCKING | `scripts/verify_syncmap.py` (a version bump suppresses the CHANGELOG-bullet check, so a feature PR sneaking one in evades that guard — review catches it) |
| Prompt rule edited in `app/initial_workspace_default/CLAUDE.md` (chat-sandbox-only bundled fallback) | mirror the same section in `config/claude_md_template.txt` (server-rendered — `WorkdirManager.run_init` overwrites the bundled file with this on the sandbox's common path, `is_sandbox=True`; `agnes init` on a laptop also renders this template via `GET /api/welcome`, but with `is_sandbox=False`, so a section whose wording differs by surface must branch on `is_sandbox` rather than stay literally identical — see the "Charts" section for the pattern) | BLOCKING | `tests/test_chat_answer_provenance_and_charts.py::test_raw_template_section_does_not_drift` (surface-invariant sections) + `::test_sandbox_render_section_does_not_drift` (surface-dependent sections — pin the bundled file against the template's `is_sandbox=True` *render*, not its raw source) + `tests/test_chat_general_question_rails.py` (the "General questions" and "Pictures and illustrations" sections, plus their condensed copy in `app/chat/agent_profile.py::GENERAL_QUESTION_RAILS` — a persona replaces the file, so a rule that lives only in the file never reaches a persona-backed agent) |
| Dependency added to (or dropped from) the chat-sandbox image, `app/initial_workspace_default/docker-sandbox/Dockerfile` (apt or pip) | bump `LABEL agnes.chat-sandbox.contract` with a `vN:` note saying what a stale image loses, the same number in `docs/cloud-chat.md`'s "confirm the contract label reads `N`", and a case in that file's sandbox-image guards. The image is operator-built and a sandbox has no root and, under `chat.docker_egress_mode: none`, no egress — so nothing the image omits can be obtained at runtime, and a turn that needed it degrades silently rather than failing. `matplotlib` (v2), the office packages (v3, #1977), the `mcp` pin (v4) and `jq` (v5, #2691) are the same bug four times | BLOCKING | `tests/test_chat_answer_provenance_and_charts.py::test_the_contract_label_matches_what_the_docs_tell_operators_to_expect` (partial — pins the label and the docs number to each other, not either to the dependency) |
| `/api/` route gains or loses a typed success response (`response_model=` / Pydantic return) | `make update-openapi-snapshot` + `python scripts/list_untyped_api_routes.py --write` (the ratchet only shrinks; a NEW untyped route needs a reason in the PR) | BLOCKING | `tests/test_openapi_snapshot.py` + `tests/test_api_response_typing_ratchet.py` |
| Field added/changed in `app/brand_assets/brand.schema.json` | `scripts/brand_from_tokens.py` (`PAPER_TO_REGISTRY`) + regenerated `app/brand_assets/agnes-paper.json` + `app/branding.py` (`BRAND_TO_THEME_KEY`/`BRAND_TO_DS_EXTRA`) + `docs/branding.md` table | BLOCKING | `tests/test_brand_schema.py`, `tests/test_brand_from_tokens.py`, `tests/test_branding.py::test_default_brand_is_identity_over_paper_tokens` |
| New or changed `--ds-*` token in the `paper`, `blue`, bare `:root` or `dark` blocks of `design-tokens.css` | regenerate `app/brand_assets/agnes-{paper,navy,blue}.json` (`python scripts/brand_from_tokens.py`) | BLOCKING | `tests/test_brand_from_tokens.py::test_committed_default_brand_is_fresh`, `::test_legacy_theme_brand_validates_and_is_fresh` |
| Parameter-free GET HTML route added/removed under `app/web/` | the `gate` record in `web/pages/<page>.json` (`.venv/bin/python scripts/list_web_routes.py --write`) — a new page is gated or the manifest test fails | BLOCKING | `tests/test_web_pages_manifest.py` |
| Template or design-system CSS change under `app/web/templates/`, `app/web/static/css/` | the a11y allowlist `web/gates/a11y-allowlist.json` only shrinks and the layout gate stays green | BLOCKING | `frontend-gates` workflow (`web/gates/a11y.spec.ts`, `web/gates/layout.spec.ts`) + `tests/test_design_system_contract.py` via the post-edit hook |
| New AG-UI event type in `app/api/agent_sse.py`, new `nav_style` option, or new `data-theme` palette | `config/schemas/ui-vocabulary.json` enum + the design spec that owns the vocabulary | BLOCKING | `tests/test_ui_vocabulary_contract.py` |
| A `route` record in `web/pages/<page>.json` is added, or its `spa` flag flips | the file route under `web/src/routes/`; a `src/audit_posture.py` GET entry for `<path>`; a shell test. A flip turns the a11y and layout gates on for that path, so it lands only with `frontend-gates` green | BLOCKING | partial — `tests/test_spa_shell.py` + `tests/test_audit_read_posture.py` |
| A `response_model` is added or changed on a route the SPA consumes | `tests/snapshots/openapi.json` via `make update-openapi-snapshot`; `web/src/api/schema.d.ts` via `pnpm --dir web gen:api`; both committed | BLOCKING | `tests/test_openapi_snapshot.py` + the `web` CI job's `git diff --exit-code` drift guard |
| A change on the Agents page, in the agent conversation or the chat feature (the `paths` of `.claude/rules/agents-ui.md`) | the rules in `.claude/rules/agents-ui.md`, checked in Chromium and WebKit at its viewports; a new kind of fault found there gets its rule in the same PR (`.claude/skills/agents-ui-audit/SKILL.md`) | BLOCKING | none — review only (`agnes-reviewer-ui`) |
| A UX principle is added, changed or retired (`docs/ux-principles/<slug>.md`) | its line in `.claude/rules/ux-principles.md` (Rule sentence verbatim), its guard and the tests its Enforcement names, and its `web/ux-exemptions.json` entries — all in one PR; a new or changed Rule is confirmed by the product owner and stays `proposed` until then (`.claude/skills/agnes-ux-principles/SKILL.md`) | BLOCKING | yes — `tests/test_ux_principles.py` + the principle's own tests (`web/src/patterns/ux-list-quick-filter.test.ts` for `list-quick-filter`) |
| Agent, skill, slash command or path rule added, renamed, removed or re-described under `.claude/` | the generated Codex layer: run `scripts/dev/sync_codex_kit.py` and commit what it writes (`.agents/skills/`, `.codex/agents/`, and each explicit-only skill's `agents/openai.yaml`) | BLOCKING | `tests/test_codex_kit.py` |
| New or changed hook in `.claude/settings.json` | port it to `.codex/hooks.json` as a dispatch through `scripts/codex_hook.py` (Codex reads that file from the main checkout even in a worktree), or exempt the event in `tests/test_codex_kit.py` with a reason | BLOCKING | `tests/test_codex_kit.py` |
| Node version for `web/` | `.nvmrc` and `devEngines.runtime.version` in `web/package.json` (same exact version, then `pnpm --dir web install` to re-lock); the Dockerfile `web` stage base `node:22-alpine` stays on the same major. CI reads `.nvmrc` through `setup-node`'s `node-version-file` | BLOCKING | `tests/test_node_version_pin.py` |

### Parity enforcement reality

Parity is not just `X.py` ↔ `X_pg.py`. Backend selection lives in
`src/repositories/__init__.py` (a `{backend: (module, class)}` dispatch table
keyed off `use_pg()` / `DATABASE_URL`); callsites import `*_repo()` factory
functions, not repo classes. Two guards back the sync-map:

- **Static:** `tests/test_backend_split_guard.py` scans for direct repo
  instantiation + `get_system_db()` callers.
- **Dynamic:** `tests/db_pg/_parity_sweep_util.py` drives both backends through a
  `TestClient` and diffs the HTTP status of every parameter-free route. A
  route backed by a Postgres-only repo (PG-first ratchet, A3) is legitimately
  expected to diverge — it is listed (route → one-line reason) in the sweep's
  `_PG_ONLY_ROUTE_EXEMPTIONS` (`dict[str, str]`) and excluded from the diff,
  but `assert_pg_only_exemptions_fail_clean` still requires it to answer a
  TYPED `501` on DuckDB — status `501` AND `body["error"] ==
  "requires_postgres_backend"` (the translated `RequiresPostgresBackend`) —
  never a raw 500, and never an unrelated 4xx accepted just because it's
  also an error status.

The parity reviewer flags exactly what these guards cannot see.

### API coverage (REST × CLI × MCP)

Every new REST `/api/*` endpoint — except health checks, webhooks, OAuth
callbacks, and internal/SSE routes — must also be:

> **Standing exemption — admin credential-provisioning writes.** Endpoints
> whose request body carries or reconfigures upstream credential trust (vault
> secret writes, OAuth client registration/config) are CLI-reachable but
> deliberately **never** MCP-exposed: an agent-invokable tool that can
> re-point which upstream a credential authenticates against is a
> privilege-escalation seam, not a convenience. Classify them `_EXEMPT` with
> a pointer to this paragraph.

> **Standing exemption — spending-authority writes.** Endpoints that create
> or change what an agent may spend (Spending Mandates — create, edit and
> revoke — Spending Allowances,
> the wallet key and RPC URL, Merchant status, freezes) are human-only:
> CLI-reachable, never MCP, never reachable from a sandbox (ADR-0003).
> Classify them `_EXEMPT` with a pointer to this paragraph.

> **Standing exemption — operator security-posture diagnostics.** Endpoints
> whose *response* enumerates the instance's security/auth configuration
> posture (which login doors exist, whether bootstrap is still open, mail
> transport state — e.g. the new-instance doctor) are CLI-reachable but
> deliberately **never** MCP-exposed: an agent-invokable one-call posture
> scanner hands a prompt-injected session exactly the reconnaissance it
> needs. Classify them `_EXEMPT` with a pointer to this paragraph.

- **CLI-reachable:** a command under `cli/commands/` that calls the endpoint over
  HTTP via `cli/client.py`. A new endpoint needs no new case in
  `tests/test_cli_api_parity.py`, which keeps its existing ones.
- **MCP-exposed:** a foundation tool in `app/api/mcp/foundation_tools.py` (the
  shared registry both remote transports serve), or a `tool_registry` passthrough
  row registered by `app/api/mcp/tools_generator.py`. The stdio server
  (`cli/mcp/server.py`) is a deliberately closed set pinned by
  `tests/test_mcp_tool_parity.py` — adding a tool there is a conscious test
  update, not the default route to MCP exposure.

Refresh the endpoint inventory with `make update-openapi-snapshot` (generated by
`scripts/generate_openapi.py` into `tests/snapshots/openapi.json`).

**Enforcement reality:** structurally gated. `tests/test_api_docs_coverage.py`
fails if a public `/api/*` endpoint is undocumented;
`tests/test_documentation_api_triple_surface.py` is a ratchet that fails if a NEW
endpoint is neither classified as triple-surface (`_COHORT`, CLI + MCP verified)
nor consciously REST-only (`_EXEMPT`). Existing endpoints are grandfathered. The
review check below catches wiring *quality* the gates can't see (e.g. a CLI
command that exists but calls the wrong endpoint).

### Python lint (ruff)

The `ruff` job in `ci.yml` (part of the required `test` check, on a pull
request and in the merge queue) runs `ruff check .` over the whole tree with
the ruff version `uv.lock` pins, and the tree must be clean. It blocks a small,
explicit rule set, `[tool.ruff.lint] select` in `pyproject.toml`: pyflakes
(`F`: undefined names, unused imports and variables, redefinitions, repeated
dictionary keys), three bugbear rules (`B006` mutable default arguments,
`B017` `pytest.raises(Exception)`, `B023` closures over a loop variable),
pylint's errors (`PLE`), logging misuse (`LOG`, such as `logger.exception`
outside an `except` block), `RUF006` (an `asyncio` task whose reference is
dropped) and `DTZ` (a `datetime` without a time zone).
`B008` (calls in default arguments) is left out: FastAPI dependencies and typer
options are declared that way, so it only flags correct code. The rule set does
not follow ruff's defaults, so a ruff upgrade does not change what blocks. An
exception that covers a whole file is a `per-file-ignores` entry in
`pyproject.toml`; one line takes `# noqa: <code>` with the code named
([`REVIEW.md`](REVIEW.md) §1). Style (import order and modern annotations,
ruff's `I` and `UP` rules, and `ruff format`) is not gated: the post-edit hook
fixes it in every file an agent edits without blocking the edit, and
reformatting the whole tree would conflict with every open PR. `make lint` runs the same check.

Type checking blocks per package, not over the whole tree. The `mypy` CI job
(part of the required `test` check) runs `scripts/typecheck-core.sh`, which
checks the packages listed in its `CORE_MODULES` with the mypy version and
dependencies `uv.lock` pins and the `[tool.mypy]` settings in `pyproject.toml`.
The rest of the tree is not checked, and there is no baseline file or paydown
budget. When you clean a package anyway, add its path to `CORE_MODULES`: run
`scripts/typecheck-core.sh` with the path added and it must report no errors,
and from then on the job keeps it clean. A module that uses `assert_never` has
to be on the list (`tests/test_exhaustiveness_gate.py`).

### Frontend toolchain (web/)

Only needed if your change touches `web/`. Node >= 22.13 with corepack, the
minimum pnpm 11.9.0 itself runs on
(`corepack enable && corepack prepare pnpm@11.9.0 --activate`), then
`pnpm --dir web install`. The Node version is pinned once, in `.nvmrc` and
`devEngines.runtime` of `web/package.json`: `pnpm install` downloads that
Node into `web/node_modules` and every `pnpm` script and `pnpm exec` runs on
it, whatever `node` is on `PATH`, so local runs match CI and the Docker image.
Run tools through `pnpm`, not a bare `node node_modules/...`. The first
install on a machine downloads the Node archive from the URL in
`web/pnpm-lock.yaml` for the platform (`nodejs.org`, or
`unofficial-builds.nodejs.org` for Alpine arm64); after that it comes from the pnpm store,
also offline. The one command that mirrors CI is
`pnpm --dir web check` (oxfmt + oxlint, the
Agnes ESLint rules, tsc, vitest, vite build; `pnpm --dir web precheck` applies
the fixes). The post-edit hook runs eslint and oxlint `--fix` on every edited
`web/src/**/*.ts(x)` and the pinned oxfmt on every edited file under `web/`
(CSS, JSON, Markdown, YAML, HTML and scripts too; oxfmt skips what
`web/.oxfmtrc.json` ignores), so `Web static` does not fail on format. It does
not run tsc: a whole-project typecheck took about 50 s per edit. Instead the
`Stop` hook (`scripts/dev/web_typecheck.py`) runs `tsr generate` and an
incremental `tsc --noEmit` once at the end of a turn that edited web
TypeScript (and `SubagentStop` does the same for a subagent working in a
worktree of its own, such as an `/agnes-build` builder; a subagent sharing the
parent's checkout leaves the check to the parent's `Stop`), skips it when the web TypeScript is unchanged since the last clean
run, and reports the result to the person without blocking; a typecheck that
cannot run says so instead of passing. Its build-info and state files live in
the worktree's git directory, never in the tracked tree. A file
oxfmt cannot parse blocks the edit. The tools run from `web/node_modules/.bin`,
not through pnpm, and `node` comes from `PATH` or, failing that, `fnm env`.
Without `web/node_modules` or `node` the hook prints a one-line hint and exits
0, so a checkout that has only ever run the Python side never fails an edit
over a missing optional toolchain. `web/src/api/schema.d.ts` is generated, committed current and never
hand-edited (`pnpm --dir web gen:api`); `web/src/routeTree.gen.ts` is generated
and git-ignored (`pnpm --dir web gen:routes`, run by `typecheck`, `build`,
`dev` and `test`). Full
recipe: [`docs/frontend-spa.md`](docs/frontend-spa.md).
