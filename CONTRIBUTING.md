# Contributing to Agnes

This file is the single source of truth for change-safety invariants. The
`/agnes-review` review team walks the sync-map below; human contributors should
too. Full design: `docs/superpowers/specs/2026-06-05-agnes-dev-agent-kit-design.md`
(agents: `docs/superpowers/specs/2026-05-15-agnes-agents-design.md`).

## Dev workflow

1. Work on a branch (or an isolated git worktree).
2. TDD: write the failing test first, then the minimal implementation.
3. Keep customer-specific content out of what ships. The repository is private,
   so docs, PRs and commits may reference internal repositories and Linear
   issues — but the Docker image built from it runs on every customer's
   instance, so code, comments, config defaults, templates and root files
   (including `changelog.d/` fragments) must not name a customer, project ID,
   internal hostname, service-account email, instance slug or secret. See
   [Shipped content](#shipped-content).
4. Run the **fast lane** before pushing (2:57): `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`. The full suite runs in CI on the push — do not run it locally as a matter of routine.
5. Add a CHANGELOG fragment (`changelog.d/<slug>.md`, see `changelog.d/README.md`) for any user-visible behavior change. A feature/fix PR never edits `CHANGELOG.md` itself — only the daily release-cut PR does, when it folds the fragments in.

### Parallel worktrees

For a second, parallel session, create the worktree with
`scripts/dev/worktree-spawn.sh <branch> [base]`. It creates
`.worktrees/<branch-slug>` off the base (default: the current `HEAD`) and
symlinks `user/`, `.venv/`, `.env` and `data/` back to the main checkout, so
the worktree has its own source files but shares the local state.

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

Worktrees Claude Code creates on its own (`.claude/worktrees/<name>`, from the
desktop app or `isolation: "worktree"`) get the same links: a `SessionStart`
hook in `.claude/settings.json` runs `scripts/dev/worktree-link-shared.sh` on
every session start (a no-op in the main checkout). The script is idempotent,
links only what the worktree lacks and the main checkout has, and never
replaces a real directory or file, so a worktree with its own `.venv` keeps it.
Run it by hand to repair an older worktree:
`scripts/dev/worktree-link-shared.sh <worktree-dir>`. A worktree that already
holds a stub `.venv` (left by an earlier `uv run`, no `bin/` inside) is not
relinked: `rm -rf .venv` in that worktree first. The links point at the same
single-writer state as the main checkout, so the rules above apply to these
worktrees too. Without a linked `.venv`, create one with the install line in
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
close the issue with a comment that documents the audit.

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

## Existing code is not precedent

Agents extend what they see, so one workaround in the codebase becomes the
pattern the next ten changes copy. Much of the existing code predates the
rules in this file and in `CLAUDE.md`: heavily commented modules, the
`os.environ.get(X) or get_value(...)` override pair, `app/support_config.py`
reading its settings from the environment, the frozen DuckDB app-state
repositories, `base.html`. A neighbour that breaks a rule is the thing to
migrate, not the pattern to copy — "the file next to it does the same" is
never the justification for a new instance. Before extending a pattern, check
it against the rules here and the paved paths in
[`REVIEW.md`](REVIEW.md#4-paved-paths); when they disagree, the rule wins.
Migrating the old code is not part of your change unless it is small and in
the file you already touch; otherwise record it in the PR description.

## A repeated mistake is fixed in structure, not in prose

When the same kind of mistake is corrected a second time — by a reviewer,
Devin, CI or a person — the fix is not another paragraph of guidance. In
order of preference:

1. **Make it impossible.** A type, a single entry point, a module boundary:
   the `*_repo()` factory, the typed `RequiresPostgresBackend`, the one
   markdown sanitizer. Code that cannot express the mistake needs no rule.
2. **Make CI fail on it.** A contract test, a static guard, or a check in
   `scripts/verify_syncmap.py` over the diff's added lines. When existing code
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
  rollup needs it. Dependabot PRs already re-lock. The daily release cut is the
  one exception: it moves only the project's own version line in `uv.lock`
  (`scripts/release_cut.py`) and never runs `uv lock`, because a newer uv
  rewrites the lock header and `release-cut-approve.yml` then refuses the cut.
- **Never let tooling re-lock for you.** `uv run`, `uv sync`, `uv export` and
  `uv tree` rewrite `uv.lock` whenever it is behind `pyproject.toml`; pass
  `--frozen` (the repo's hooks already do). A dirty `uv.lock` you did not mean
  to change is `git checkout -- uv.lock`, never a commit.

Build the local venv with the extras the test lanes need:

```bash
python3 -m venv .venv && source .venv/bin/activate
uv pip install ".[dev,server,extraction,session-analysis]"
```

The image installs `extraction` and `session-analysis`, and CI's test shards
install `dev server extraction` (`scripts/ci/install-from-lock.sh` in
`.github/workflows/ci.yml`). Without them, tests fail locally with
`extraction_dependencies_missing` while CI is green. This venv resolves from
the ranges; `INSTALL_PYTHON=.venv/bin/python scripts/ci/install-from-lock.sh
dev server extraction session-analysis` installs the exact locked set instead.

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
outside collaborator's PR needs a human approval; the daily release-cut PR is
approved by `release-cut-approve.yml`, and by a human only while its token is
missing — a human always queues it.
Like a human's approval under this ruleset, Devin's persists across later
pushes (Devin re-reviews only some of them) and falls to a later Devin review
that lists issues. What follows from that, for an agent or a person:

- **Make the PR ready as soon as it is finished — that is what starts the
  review.** Devin reviews ready (non-draft) PRs, typically about 15 minutes
  after the PR goes ready, and ignores drafts, so a
  finished PR left in draft waits for a verdict that never comes, and without
  that verdict there is no approval and no queue entry. Draft is for what is
  genuinely unfinished or what you deliberately do not want merged — work in
  progress, a branch opened early just for CI, a PR blocked on a question, one
  opened for discussion, a stack's safety-net branch
  (`gh pr create --draft`) — not for a change that is done and waiting to be
  looked at. Flip it when the change is complete, its `changelog.d/` fragment
  is in, and the lane you owe is green.
- **Arm the two switches at un-draft time.** *Autofix* — Claude Code desktop's
  CI monitor (the CI popover's checkboxes, or `ccd_pr set_monitor` with
  `auto_fix` + `address_comments`, one switch on this machine) — wakes the
  session on CI failures, merge conflicts and review comments, so Devin's
  findings get addressed rather than polled for; without the desktop app, watch
  `pulls/<N>/reviews` yourself, since Devin posts as a review and not always as
  a check. *Auto-merge* (next bullet) hands the PR to the queue once the gates
  are satisfied. The sequence is: ready → Devin review → findings addressed →
  clean verdict approves → queue. On a PR that already carries an approval from
  an earlier head — it went back to draft, or took commits after the bridge
  approved it — arm auto-merge only once Devin's status is on the current head:
  the ruleset does not dismiss an approval on push
  (`dismiss_stale_reviews_on_push: false`) and the bridge withdraws one only
  when a later verdict lists issues, so an early arm can queue a head Devin
  never saw.
- **To land a ready PR, queue it:** `gh pr merge <N> --merge --auto` (or "Merge when ready" in the UI). The queue builds `main`
  plus your PR plus whatever else is queued, runs the required checks on that
  merged result once (`ci.yml` runs on `merge_group`), and merges. The merge
  method is the queue's (merge commit), set in the ruleset, not per PR.
  GitHub deletes the head branch after the queue merges it (repo setting *Automatically delete head branches*).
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
- **The daily release-cut PR goes through the same queue.** Queue it after the
  feature PRs you want in that version have landed; a fragment merged after
  the cut PR opened rides the next day's cut, and a cut PR that conflicts with
  `main` is closed and re-dispatched, never resolved by hand
  (`docs/RELEASING.md`).
- **A PR that answers a client-reported problem carries its tracker ID** in the
  title, body or branch name, so the client-side issue links back to what
  shipped; the rules are in `.claude/skills/agnes-feedback-triage/SKILL.md`.

### Commits and attribution

Keep commit messages clean and concise. The `Co-Authored-By: Claude …` commit
trailer and the standard Claude Code footer in a PR body are accepted, since
the agent tooling appends them. Nothing else advertises AI authorship: not
commit subjects, commit bodies beyond that trailer, PR titles, code comments
or docs.

## Testing conventions

**API tests share one app.** A function-scoped fixture does not call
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
  non-admin caller (an ordinary user, a scoped `AgentPrincipal`, a
  `SessionPrincipal`) that is denied or narrowed by construction — e.g. a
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

## Verification loop

Before claiming a change is done, run the checks cheapest-first and fix what
fails until each passes:

```bash
python3 scripts/verify_syncmap.py                                       # instant, no venv
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q   # seconds to ~2 min
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q       # ~3 min
/agnes-review                            # judgment only, once the above are green
```

`scripts/verify_syncmap.py` covers the sync-map rows that have no test guard.
The ordering is the point: anything a script can decide should never cost an LLM
reviewer a finding. The step-by-step loop (which guards to run for which diff,
how to treat WARN findings, when to add a new check) is
`.claude/skills/verify-agnes-change/SKILL.md`.

### Test lanes — what to run locally, and what CI runs

**The full suite is CI's job, not yours.** It is ~24 000 tests, split in CI
across the main test shards and the Postgres shards, and 10:28 locally. Running it before every push — then
again after each review round — is where a two-line fix turns into a two-hour
merge, and it buys nothing CI is not about to compute anyway. The pre-push gate
goes from 12:25 to 2:57 measured on the same machine.

**One full lane per machine, ever.** CPU is budgeted per host, not per session:
five parallel builders each running a `fast` lane on one 12-core laptop measured
load 18-20, a 17-second test file taking over ten minutes, one builder
watchdog-killed and a false red pushed and retracted (#2295). Parallel agents on
one host run `--lane impacted` only; the host's one `fast` lane runs once, before
the push. Under load a single failure is unproven until it reproduces on an idle
machine — never push or report a red you have not reproduced. And do not re-run
a lane because `main` moved: CI is about to test that head anyway.

| Lane | Command | What it is |
|---|---|---|
| `impacted` | `pytest tests/ connectors/ --lane impacted -n auto -q` | Only the test files this branch's diff plausibly touches. Falls back to `fast` — never to the full suite — when the diff is too broad to target (a merge magnet like `src/db.py`, or a match set covering >25% of the suite's runtime). Inspect the selection with `python3 scripts/dev/impacted_tests.py --json`. |
| `fast` | `pytest tests/ connectors/ --lane fast -n auto -q` | 12 989 tests, **2:57** (1:59 with `AGNES_TEST_MAX_WORKERS=10` on a 14-core machine — the default cap of 6 is tuned for the full suite's memory profile, and the fast lane is cheaper per worker). Every test whose recorded runtime sits under the ~150 ms floor a test pays the moment it builds a `system.duckdb` — i.e. the half of the suite that is pure unit work — **plus every test with no recorded duration**, so a test you just wrote is always in. |
| full | `pytest tests/ connectors/ -n auto -q` | 24 231 tests, **10:28**. CI runs this on every push. Locally: when CI is red and the failure will not reproduce under a narrower lane, or when you touched a merge magnet and want the answer before the round trip. |

Two things every lane needs. Activate the venv (`source .venv/bin/activate`),
not just call `.venv/bin/pytest`: some tests shell out to host scripts such as
`scripts/ops/agnes-compose-file.sh` that use whichever `python3` is on `PATH`
for PyYAML, so without an activated venv `tests/test_startup_chat_egress_profile.py`
fails locally while CI is green. And always pass `connectors/` next to
`tests/`: every connector keeps its tests beside its code, so `tests/` alone
silently skips them.

**A documentation-only change needs no lane.** Run
`python3 scripts/verify_syncmap.py` and the always-run doc guards listed in
`scripts/ci/ci_scope.py` (`ALWAYS_RUN`), and stop there. A lane over prose
computes nothing CI will not, and on a shared host an over-parallelised lane
produces phantom failures that cost more to disprove than the run was worth.

What CI treats as documentation-only is decided by `scripts/ci/ci_scope.py`: a
pull request or merge-queue entry in which every changed path is a root-level
`*.md`, `LICENSE`, or a `*.md` under `docs/`, `.claude/` or `changelog.d/`.
Such a diff skips the test matrix and `docker-build` and runs only the
`docs-tests` job: the test files whose string literals name the changed tree
(or a `*.md` glob), plus `ALWAYS_RUN`. Everything else runs the full suite: a
non-markdown file under those trees, a markdown file that non-test runtime code
names (`docs/api-reference.md` is rendered by the web and CLI, and root
`CLAUDE.md` and `README.md` are named too), and any push. A push to `main` is
the exception: when the merge queue's `merge_group` run already passed on that
commit, CI does not test it again. `release.yml` decides whether to build an
image with its own rule, `scripts/ci/docs_only_change.py`.

Both lanes print which lane ran in the pytest header and a kept/deselected line
in the summary, so a green run can never be mistaken for a full one. Machinery:
the root `conftest.py` and `scripts/dev/impacted_tests.py`; ratchets in
`tests/test_test_lanes.py` (which fail if the fast lane stops being fast, or
starts covering so little that green means nothing).

**Where a full local run still earns its keep:** a change to `src/db.py`, the
repository factory, `tests/conftest.py` or `app/main.py` — the merge magnets the
selector refuses to guess about. Everything else: push, and read CI.

**A PR that gets no CI is not reviewable, whatever it targets.** `ci.yml`'s
`pull_request` trigger runs only for PRs into `main` and `integration` — the
filter was removed once (67c80b378) and deliberately re-added (ce4f16cb2) to
keep the suite off PRs into a stack base such as `mf/semantic-layer-v0`. So a
PR into a stack base or a `claude/*` branch gets **no workflow run at all**
and shows a **green rollup that asserted nothing**, which reads exactly like a
passing run. Stack work that needs CI targets `integration`, or lives on a
`feature/**` branch (the `push` trigger covers those). When you check a PR's
status, confirm the check NAMES are present (`test-shard (1..12)`,
`test-pg (1..16)`) — "no red" is not the same as "tested". Stack bases are
also unprotected, so `gh pr merge --auto` on one merges immediately rather
than waiting for anything.

## Sync-map

Surfaces that must change together — and that CI does **not** fully guard. When
you touch the left column, update the middle column **in the same change**. Each
review finding cites two `file:line`: where the change landed, and where the
mirror is missing.

| Change | Mirror surface that MUST update | Severity | CI guard? |
|---|---|---|---|
| Method on an EXISTING (frozen pre-A3) `src/repositories/X.py` pair | sibling in `src/repositories/X_pg.py` | BLOCKING | partial |
| New app-state repo (PG-first ratchet, A3 — DuckDB app-state is frozen) | `src/repositories/<name>_pg.py` ONLY, registered `PG`-only in the `_REGISTRY` factory table — no DuckDB module, no DuckDB `_REGISTRY` entry | BLOCKING | `tests/test_repository_registry.py` + `tests/test_repository_registry_pg_first_ratchet.py` + `tests/db_pg/test_repo_module_pg_first_ratchet.py` (all static) |
| New callsite reading app-state | go through a `*_repo()` factory fn — never direct repo instantiation or raw `get_system_db()` | BLOCKING | `tests/test_backend_split_guard.py` (static) + `tests/db_pg/_parity_sweep_util.py` (dynamic; PG-only routes use the documented `_PG_ONLY_ROUTE_EXEMPTIONS` mechanism, not a bare skip) |
| New repo method on an EXISTING (frozen pre-A3) pair | extend the matching `tests/db_pg/test_<cluster>_contract.py` | BLOCKING | partial |
| New schema change (A3 — DuckDB ladder frozen) | Alembic revision ONLY (`migrations/versions/`) + `src/db_pg.py` `Base.metadata` — no `_vN_to_v(N+1)` step in `src/db.py`; `SCHEMA_VERSION` must stay at `FROZEN_DUCKDB_SCHEMA_VERSION` | BLOCKING | `tests/test_db_schema_version_frozen.py` (freeze) — `tests/test_db_schema_version.py` remains the integration gate for the frozen ladder's pre-A3 steps |
| `SCHEMA_VERSION` bump in `src/db.py` | the version stated in `docs/runbooks/wal-recovery.md` — it is what an operator compares a recovered database against, so a stale one sends them to restore a database the binary would reject | BLOCKING | `tests/test_runbook_wal_recovery.py` |
| New `ResourceType` enum value | `ResourceTypeSpec` in `app/resource_types.py` `RESOURCE_TYPES` | BLOCKING | `scripts/verify_syncmap.py` (full sweep) |
| New entity-scoped endpoint | `Depends(require_admin)` or `require_resource_access(...)` from `app/auth/access.py` | BLOCKING | `tests/test_route_auth_guard.py` (proves *some* auth) + `scripts/verify_syncmap.py` (WARN on authn-only entity routes) |
| New REST `/api/*` endpoint | a CLI command + an MCP tool that reach it (see "API coverage" below) | BLOCKING | `tests/test_documentation_api_triple_surface.py` (triple-surface ratchet) + `tests/test_api_docs_coverage.py` (docs) |
| New REST `/api/*` endpoint | smoke coverage on both app-state backends — add the `"METHOD /path"` to a `Test*Smoke.COVERED_ROUTES` set in `tests/db_pg/test_endpoints_smoke.py` with a test against `seeded_app_both` (a PG-only route asserts the typed `501 requires_postgres_backend` on DuckDB), or a justified `KNOWN_UNTESTED` entry there | BLOCKING | `tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded` — runs only in the `test-pg` CI shard, so no root-level guard or `verify_syncmap.py` warning catches a miss locally |
| New `POST`/`PUT`/`PATCH`/`DELETE` HTTP route | declare its audit posture in `src/audit_posture.py`'s `POSTURE` dict — a real cataloged action from `src/audit_events.py`, or `"exempt:<reason>"` using a reason from the closed `EXEMPT_REASONS` vocabulary. The declared action is what `AuditFallbackMiddleware` emits when the handler writes no row itself, so it must describe the domain effect (`prompt.delete`), not the HTTP shape. **There is no `"fallback"` value any more** | BLOCKING | `tests/test_audit_route_posture.py` + `tests/test_audit_declared_actions.py` |
| New `GET` or WebSocket route | declare it in `READ_POSTURE` / `WS_POSTURE` the same way. A read gets a real action when it returns data content, secrets/tokens, another user's data, or the audit trail itself; everything else is `"exempt:<reason>"` | BLOCKING | `tests/test_audit_read_posture.py` |
| New worker job kind (`register_kind(JobKind(name=...))` in `app/worker/kinds.py`) | an entry in `src/audit_posture.py`'s `JOB_POSTURE` dict — the generic `job.run` when the handler writes no `log_safe` row of its own, a more specific cataloged action when it does | BLOCKING | `tests/test_audit_nonhttp_posture.py::test_every_job_kind_declares_posture` |
| New surface emitting a claim, quote, or claim-derived attr (search result, chat answer, export, digest, …) | read through `src/repositories/facts_pg.py`'s visibility helpers (`_visibility_predicate`/`_audience_context`) — a PR adding one without touching that module is a blocking review finding | BLOCKING | partial (`tests/db_pg/test_facts_read_pg.py`, `tests/db_pg/test_facts_audience.py` pin the helpers' own behavior; no static ratchet catches a new caller that bypasses them) |
| New audit action string | an entry in `src/audit_events.py`'s `CATALOG` (or a prefix in `DYNAMIC_ACTION_PREFIXES`), and the write goes through `src.audit_helpers.log_safe` — never `audit_repo().log()` directly outside the repo layer | BLOCKING | `tests/test_audit_catalog.py` |
| User-visible behavior change | a CHANGELOG fragment `changelog.d/<slug>.md` (format: `changelog.d/README.md`) — never an inline `[Unreleased]` bullet, never a version bump; the dedicated cut PR folds the fragments in, see `docs/RELEASING.md` | BLOCKING | `scripts/verify_syncmap.py` (skipped on a release-cut) + `tests/test_changelog_integrity.py` (fragment shape, fold rehearsal, no inline bullets) |
| A merge that touches `CHANGELOG.md` (esp. merging `main` into a long-lived branch) | the released region stays byte-identical — your bullet belongs in a `changelog.d/` fragment, never inside a shipped section. The baseline is `pyproject.toml`'s `[tool.agnes] released_changelog_sha256`, re-stamped only by a real cut; `--rebaseline` is for a deliberate, reviewed edit to shipped notes, not for clearing the guard | BLOCKING | `tests/test_changelog_integrity.py::test_released_region_matches_the_stored_checksum` |
| New connector extractor | `_meta` table contract (`table_name, description, rows, size_bytes, extracted_at, query_mode`); see `connectors/keboola/extractor.py` as canonical example | BLOCKING | partial |
| `query_mode='remote'` table | `_remote_attach` row in `extract.duckdb` when the table is served through a DuckDB ATTACH view; an engine that ships each statement to the upstream (dispatched by `src/remote_engines.py`, e.g. Databricks) writes it only for its optional ATTACH | BLOCKING | `scripts/verify_syncmap.py` (connector must mention `_remote_attach`) |
| New or changed parquet-writing module outside `connectors/*/extractor.py` (a connector's transform/incremental/parquet-io module, or `src/ingest/tabular.py`) | (a) publish through `src/parquet_publish.py`'s atomic-publish protocol (`atomic_publish`, or the `atomic_publish_temp_path` + `atomic_publish_finalize` pair for a write too spread out to nest in one `with`) — never a direct `pq.write_table`/`df.to_parquet`/DuckDB `COPY … TO … (FORMAT PARQUET)` onto the destination, because the orchestrator's MD5 hasher, a master DuckDB view's glob, and `agnes pull` all treat that path as already-complete and will hash/serve/ship it mid-write; (b) stay matched by the architecture-gate globs in `.claude/agents/agnes-reviewer-architecture.md` and the routing table in `.claude/commands/agnes-review.md`, so `agnes-reviewer-architecture` actually fires on it | BLOCKING | `tests/test_review_gate_coverage.py` (census of parquet-write call shapes ⊆ gate globs) |
| Change to WHICH parquet layout wins for a table — the flat `data/<table>.parquet` or the sibling `data/<table>/` partition directory | change the ONE shared comparator, `src/parquet_publish.py`'s `partition_dir_supersedes_flat` (the fresher layout wins: any part with mtime `>=` the flat file's, so a tie goes to the directory), never a rule restated at a call site. Every precedence site must keep routing through it: `src/orchestrator.py`'s `_update_sync_state` (what the manifest advertises, i.e. what `agnes pull` ships) and `app/utils.py`'s `resolve_local_parquet_glob` + `local_parquet_size_bytes` + `resolve_local_layout_target` (what `/api/v2/schema`, `/api/v2/scan`, `/api/v2/sample`, the catalog and the profiler read). A second copy of the verdict makes the manifest and the read surfaces serve DIFFERENT data with nothing to say so — the failure mode #1339 was filed for, in a new direction. Only the LOSING flat sibling is ever reclaimed (`retire_superseded_parquet`), and only when the directory won; in the mirror direction nothing is deleted | BLOCKING | partial (`tests/test_parquet_retire_superseded.py` pins the comparator; `tests/test_orchestrator_sync_state_hash.py` + `tests/test_utils_parquet_layout_collision.py` pin each site in both directions; nothing statically proves a new site calls it) |
| New function-scoped test fixture needing a FastAPI app | request the session-shared `shared_app` (or `seeded_app`) — never call `create_app()` per test (~430 ms each) | BLOCKING | `tests/test_shared_app_contract.py` |
| New web page | extends `base_ds.html` / `base_page.html` (never `base.html`); CSS in `head_extra` | BLOCKING | `tests/test_design_system_contract.py` (partial) |
| A template or JS string that renders a cover `<img>` for a grid card or page hero | carries the perf contract for its layout: a grid card (`width:100%` of its column) carries `loading="lazy" decoding="async" width height srcset sizes`; a page hero (fixed-size tile) is eager with `fetchpriority="high"`, never lazy, fetches the fixed 480-px variant directly, and never carries a srcset. Exempt: an external (non-mirrored) cover URL never gets a srcset — there's no `?w=` variant to request for it; a one-off admin upload preview/thumbnail (e.g. `admin_corporate_memory.html`'s `onCoverFilePickedCmd`) isn't a repeated card layout and carries none of this contract | BLOCKING | `tests/test_cover_image_perf_contract.py` (partial — the JS string sites aren't pinned by tests) |
| New/renamed/removed user-facing web page or admin-nav entry | the chat agent's web-UI guide `app/initial_workspace_default/.claude/skills/agnes-web-guide/` — add/update/remove the page's entry so the agent describes the same product the user sees | BLOCKING | `tests/test_web_guide_skill_sync.py` (both directions: unmentioned live page, mentioned dead path) |
| A change a user can see — a page, label, button, CLI command or flag, default, or who may do what — that a page in `app/user_docs/` describes | the page itself, in the same PR: those are the user documentation served at `/documentation` on every instance and the text the chat agent answers "how do I…?" from, so a stale page is repeated to users as fact. A new user-facing feature adds or extends a page; one behind a switch declares `requires:`. Rules: [`docs/user-documentation.md`](docs/user-documentation.md) | BLOCKING | partial — `tests/test_user_docs.py` fails a link to a page that no longer exists, a direction by screen position, or an unknown placeholder; whether the prose is still TRUE is review only |
| A new, renamed or redefined domain term a user, admin or API caller sees — an entity or concept name in a payload field, CLI verb, MCP tool, UI label, config key or doc heading | `GLOSSARY.md`, in the same PR, following the `agnes-domain-language` skill (`.claude/skills/agnes-domain-language/`): the canonical term, a one-to-two-sentence definition with no implementation detail, and the synonyms to avoid. A word already on an _Avoid_ list never enters user-visible text | BLOCKING | none — review only (`agnes-reviewer-rules` §11) |
| New/changed CLI or MCP read/find command | command-UX standard (`.claude/skills/agnes-conventions/references/command-ux.md`): default scope = auto/everywhere, origin labeled, `--scope` (never a new boolean scope flag), positional term + `--limit` + `--json`, "not found" hints the next step | BLOCKING | `scripts/verify_syncmap.py` (new boolean scope flag only — the rest is review) |
| API change that refreshes `tests/snapshots/openapi.json` | `web/src/api/schema.d.ts`, which is GENERATED from that snapshot — `make update-openapi-snapshot` regenerates both, or `pnpm --dir web gen:api` on its own. A snapshot refreshed alone lands on `main` already drifted, and CI's `web` job then fails on the merge-queue build of the NEXT, unrelated PR | BLOCKING | `scripts/verify_syncmap.py` (the two paths must move together in one diff) + the `web` job's generated-files guard in `.github/workflows/ci.yml` (exact, but only once the tree is merged) |
| New MCP foundation tool | defined in `app/api/mcp/foundation_tools.py` + name appended to `FOUNDATION_TOOL_NAMES` — never hand-added to a single transport module | BLOCKING | `tests/test_mcp_tool_parity.py` |
| New local client adapter (a coding client Agnes converges on a user's machine, next to Claude Code and Codex) | a `ClientDef` in `src/clients.py` `CLIENTS` + `cli/clients/<id>.py` registered in `cli/clients/__init__.py` + shim-based contract tests (model: `tests/test_client_codex.py`) + its row in the `docs/clients.md` capability table + a `scripts/dev/codex_compat_probe.py`-style probe of the real client | BLOCKING | `tests/test_clients_docs.py` (table vs `CLIENTS`) + `tests/test_client_adapter_boundary.py` + `tests/test_clients_registry.py` |
| New Access Adapter (a Merchant whose prepaid access an agent can buy) | the adapter in `src/wallet/access_adapters.py` `ADAPTERS` with its pinned purchase URL, extraction pointer, MCP endpoint, balance URL and tool allowlist + its foundation tools in `app/api/mcp/foundation_tools.py` and its runtime tools in every agent runtime + the approval classification of each tool name + captured fixtures + `docs/on-prem-deployment.md` Appendix A row for its hosts + `app/user_docs/purchased-access.md` | BLOCKING | none — review only |
| New dependency on a cloud provider's own service (Secret Manager, a native GCS/S3/Blob client, a managed queue, Cloud Logging, KMS, the metadata server, a `google.cloud.*`/`boto3`/`azure.*` import outside `connectors/`) | explicit approval before it is written, and the PR body states the on-prem outcome: the same code path through a portable seam (the default), an on-prem alternative behind the same interface, or deliberately unavailable on-prem with a clean failure and a row in `docs/on-prem-deployment.md` Appendix B. A new outbound destination adds a row to Appendix A. Full rule: [Cloud-agnostic by default — on-prem parity](#cloud-agnostic-by-default--on-prem-parity) | BLOCKING | none — review only |
| Any added or changed code line, in any language, tests included | no comment, `TODO`/`FIXME` or commented-out code — the why goes in the PR description. Runtime-consumed docstrings (FastAPI route/model, MCP tool, Typer/Click command) and tool directives (`# noqa`, `# type: ignore[...]`) are not comments. Full rule: [No comments in code](#no-comments-in-code) | BLOCKING | none — review only |
| New configuration value or secret | a setting is an `instance.yaml` key read with `get_value(...)` on every call and editable in `/admin/server-config`; a secret is a `system_secrets` vault row (`<feature>/<name>`) read on every call and set through a write-only admin endpoint — never a new env var, Terraform variable, Secret Manager entry, `${VAR}` reference or `*_env` field, and never read once at import or in `create_app()`. Only tier-0 bootstrap values are exempt, and the PR says why. Full rule: [`docs/CONFIGURATION.md` → *Adding a configuration value or secret*](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret) | BLOCKING | none — review only |
| New user-visible switch (feature flag, theme, layout, mode) | an entry in `app.switches.SWITCHES` + a row in `docs/feature-flags.md` (see that doc's "How to add a switch") — never a hand-rolled `os.environ.get(...)` / `get_value(...)` pair | BLOCKING | `tests/test_switches.py` (registry integrity) + `tests/test_admin_configure_api.py` (editable-section derivation) |
| Feature/fix PR | never a version bump, `server.json` edit, `CHANGELOG.md` edit, or `[Unreleased]` rename — the daily `release-cut`-labeled PR (`.github/workflows/daily-cut.yml`) owns the cut, once a day, per `docs/RELEASING.md` | BLOCKING | `scripts/verify_syncmap.py` (a version bump suppresses the CHANGELOG-bullet check, so a feature PR sneaking one in evades that guard — review catches it) |
| Prompt rule edited in `app/initial_workspace_default/CLAUDE.md` (chat-sandbox-only bundled fallback) | mirror the same section in `config/claude_md_template.txt` (server-rendered — `WorkdirManager.run_init` overwrites the bundled file with this on the sandbox's common path, `is_sandbox=True`; `agnes init` on a laptop also renders this template via `GET /api/welcome`, but with `is_sandbox=False`, so a section whose wording differs by surface must branch on `is_sandbox` rather than stay literally identical — see the "Charts" section for the pattern) | BLOCKING | `tests/test_chat_answer_provenance_and_charts.py::test_the_say_where_it_came_from_section_does_not_drift` (surface-invariant sections) + `::test_the_charts_sandbox_wording_does_not_drift` + `::test_the_file_handover_wording_does_not_drift` (surface-dependent sections — pin the bundled file against the template's `is_sandbox=True` *render*, not its raw source) + `tests/test_chat_general_question_rails.py` (the "General questions" and "Pictures and illustrations" sections, plus their condensed copy in `app/chat/agent_profile.py::GENERAL_QUESTION_RAILS` — a persona replaces the file, so a rule that lives only in the file never reaches a persona-backed agent) |
| Dependency added to (or dropped from) the chat-sandbox image, `app/initial_workspace_default/docker-sandbox/Dockerfile` (apt or pip) | bump `LABEL agnes.chat-sandbox.contract` with a `vN:` note saying what a stale image loses, the same number in `docs/cloud-chat.md`'s "confirm the contract label reads `N`", and a case in that file's sandbox-image guards. The image is operator-built and a sandbox has no root and, under `chat.docker_egress_mode: none`, no egress — so nothing the image omits can be obtained at runtime, and a turn that needed it degrades silently rather than failing. `matplotlib` (v2), the office packages (v3, #1977), the `mcp` pin (v4) and `jq` (v5, #2691) are the same bug four times | BLOCKING | `tests/test_chat_answer_provenance_and_charts.py::test_the_contract_label_matches_what_the_docs_tell_operators_to_expect` (partial — pins the label and the docs number to each other, not either to the dependency) |
| `/api/` route gains or loses a typed success response (`response_model=` / Pydantic return) | `make update-openapi-snapshot` + `python scripts/list_untyped_api_routes.py --write` (the ratchet only shrinks; a NEW untyped route needs a reason in the PR) | BLOCKING | `tests/test_openapi_snapshot.py` + `tests/test_api_response_typing_ratchet.py` |
| Field added/changed in `app/brand_assets/brand.schema.json` | `scripts/brand_from_tokens.py` (`PAPER_TO_REGISTRY`) + regenerated `app/brand_assets/agnes-paper.json` + `app/branding.py` (`BRAND_TO_THEME_KEY`/`BRAND_TO_DS_EXTRA`) + `docs/branding.md` table | BLOCKING | `tests/test_brand_schema.py`, `tests/test_brand_from_tokens.py`, `tests/test_branding.py::test_default_brand_is_identity_over_paper_tokens` |
| New or changed `--ds-*` token in the `paper`, `blue`, bare `:root` or `dark` blocks of `design-tokens.css` | regenerate `app/brand_assets/agnes-{paper,navy,blue}.json` (`python scripts/brand_from_tokens.py`) | BLOCKING | `tests/test_brand_from_tokens.py::test_committed_default_brand_is_fresh`, `::test_legacy_theme_brand_validates_and_is_fresh` |
| Parameter-free GET HTML route added/removed under `app/web/` | `web/gates/pages.json` (`.venv/bin/python scripts/list_web_routes.py --write`) — a new page is gated or the manifest test fails | BLOCKING | `tests/test_web_pages_manifest.py` |
| Template or design-system CSS change under `app/web/templates/`, `app/web/static/css/` | the parity selftest stays green (mask a live element, never widen `maxDiffRatio`), the a11y allowlist `web/gates/a11y-allowlist.json` only shrinks | BLOCKING | `frontend-gates` workflow (`web/gates/parity.spec.ts`, `web/gates/a11y.spec.ts`) + `tests/test_design_system_contract.py` via the post-edit hook |
| New state-panel kind in `macros/_state.html`, new AG-UI event type in `app/api/agent_sse.py`, new `nav_style` option, or new `data-theme` palette | `config/schemas/ui-vocabulary.json` enum + the design spec that owns the vocabulary | BLOCKING | `tests/test_ui_vocabulary_contract.py` |
| A `web/spa-routes.json` entry is added, or its `spa` flag flips | the file route under `web/src/routes/`; `src/audit_posture.py` GET entries for BOTH `<path>` and `/_legacy<path>`; the page test (`tests/test_admin_*_page.py`) re-pointed to `/_legacy<path>` for its server-rendered assertions, plus a shell test. A flip additionally turns the parity and a11y gates on for that path (`web/gates/parity.spec.ts`, `web/gates/a11y.spec.ts` skip while nothing is `spa: true`), so it lands only with `frontend-gates` green | BLOCKING | partial — `tests/test_spa_shell.py` + `tests/test_audit_read_posture.py` |
| A `response_model` is added or changed on a route the SPA consumes | `tests/snapshots/openapi.json` via `make update-openapi-snapshot`; `web/src/api/schema.d.ts` via `pnpm --dir web gen:api`; both committed | BLOCKING | `tests/test_openapi_snapshot.py` + the `web` CI job's `git diff --exit-code` drift guard |
| A page `<style>` block is extracted to `app/web/static/css/<page>.css` | the `<link>` in the Jinja template AND the `stylesheets` list of that route's `web/spa-routes.json` entry | BLOCKING | `tests/test_web_asset_reachability.py` + `tests/test_spa_shell.py` |
| A page is flipped to React (`spa: true`) while its Jinja template still exists | An entry in `web/mirrors.json` naming both heads and every shared CSS/JS file; removed again in the commit that deletes the template. A page built in React with no Jinja rendering declares `"legacy": false` instead and has no entry | BLOCKING | yes — `tests/test_frontend_mirrors.py` |
| A file named by a `web/mirrors.json` entry changes | The other head of that page changes too, or the PR body says why one side is deliberately different | advisory at edit time (`scripts/frontend_mirror_notice.py` hook), blocking in CI | partial — `frontend-gates` compares the two renderings |
| Agent, skill, slash command or path rule added, renamed, removed or re-described under `.claude/` | the generated Codex layer: run `scripts/dev/sync_codex_kit.py` and commit what it writes (`.agents/skills/`, `.codex/agents/`, and each explicit-only skill's `agents/openai.yaml`) | BLOCKING | `tests/test_codex_kit.py` |
| New or changed hook in `.claude/settings.json` | port it to `.codex/hooks.json` as a dispatch through `scripts/codex_hook.py` (Codex reads that file from the main checkout even in a worktree), or exempt the event in `tests/test_codex_kit.py` with a reason | BLOCKING | `tests/test_codex_kit.py` |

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
> or change what an agent may spend (Spending Mandates, Spending Allowances,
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
  HTTP via `cli/client.py`. State-changing endpoints also get a parity case in
  `tests/test_cli_api_parity.py`.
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

### Frontend toolchain (web/)

Only needed if your change touches `web/`. Node >= 22 with corepack
(`corepack enable && corepack prepare pnpm@11.9.0 --activate`), then
`pnpm --dir web install`. The one command that mirrors CI is
`pnpm --dir web check` (eslint, prettier check, tsc, vitest, vite build).
The post-edit hook runs eslint `--fix` + prettier on every edited
`web/src/**/*.ts(x)` when `web/node_modules` exists; without it the hook
prints a one-line install hint and exits 0, so a checkout that has only ever
run the Python side never fails an edit over a missing optional toolchain. Two files are generated and must be committed current, never
hand-edited: `web/src/api/schema.d.ts` (`pnpm --dir web gen:api`) and
`web/src/routeTree.gen.ts` (any `pnpm --dir web build`/`dev`/`test`). Full
recipe: [`docs/frontend-spa.md`](docs/frontend-spa.md).
