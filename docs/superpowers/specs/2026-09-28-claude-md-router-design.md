# Root `CLAUDE.md` as a router — design

Status: proposed · Issue: #2856 (stream 9, "Prose") · Date: 2026-09-28

## Problem

The root `CLAUDE.md` is 918 lines / 78 KB. It mixes four kinds of text:
binding rules, explanations of how subsystems work, incident history, and
guidance for a different reader (analysts querying data with the `agnes`
CLI). Most of it already lives, often in more detail, in `docs/`,
`CONTRIBUTING.md` or a skill; where the copies disagree an agent cannot tell
which one is current. The inventory for this design found nine such
disagreements (see *Contradictions resolved*).

Issue #2856 sets the direction: a trust ladder (code > static checks >
guidance > human review), **every rule has one home**, area contracts of at
most ~600 words, ADRs for the *why*, and no development chronology in
guidance.

## Reader

The root `CLAUDE.md` is read by agents that develop this repository, and by
nobody else:

- Analysts never receive it. Their prompt is rendered by `src/claude_md.py`
  from `config/claude_md_template.txt` (laptop and cloud workspaces), the
  bundled `app/initial_workspace_default/CLAUDE.md` (chat sandbox), persona
  rails in `app/chat/agent_profile.py`, `config/agnes_workspace_template.txt`
  (`agnes init`) and `cli/templates/global_rails.md` (`agnes global enable`).
  Their data-querying rails are `cli/skills/agnes-data-querying.md`, which
  ships in the wheel and is served by `agnes skills show`.
- The file does ship in the Docker image (`.dockerignore` keeps it), so the
  customer-content rule applies to it.

## Target structure

One file of roughly 150–200 lines (the guard caps it at 220 lines and
20 000 bytes), in six parts:

1. **What Agnes is** — five lines and links to `README.md`,
   `docs/product/vision.md`, `docs/README.md`.
2. **How to use this file** — two sentences: before editing, read the
   linked home for the area and the `CONTRIBUTING.md` sync-map; they are
   plain Markdown and apply without Claude Code, and hooks are a convenience,
   not the check. Rules are enforced in code first, checks second, prose
   third.
3. **Hard rules** — about 15 lines, each: *rule — why — enforced by `<check>` /
   detail at `<link>`*. A rule with no check says so ("review only"). The
   rule text is a pointer; the home holds the full rule.
4. **Routing map** — a table: path pattern or change type → contract, doc,
   skill. This is the bulk of the file.
5. **Commands** — about ten lines: setup, the two lanes, the docs-only guards,
   the frontend check. Everything else links to `CONTRIBUTING.md`.
6. **Landing a PR** — five lines and links.

`AGENTS.md` stays a pointer for non-Claude agents and loses its claim that
`CLAUDE.md` holds the data-querying rails.

### Rules for writing guidance

Written for current frontier models, which follow plain instructions well and
over-apply emphatic ones:

- One sentence per rule plus its reason. No ALL-CAPS, no "NEVER", no
  repetition for emphasis.
- No incident narratives, issue-number stories or "since 2026-xx" dates;
  history belongs in git and ADRs. A reason is stated as the current
  constraint, not as the story of how it was found.
- Route instead of restating. A rule with a home elsewhere appears in
  `CLAUDE.md` only as a one-line pointer to that home.
- Every link resolves (enforced, see *Guard*).

## Section → home map (PR 1)

Classification: **A** rule enforced by a guard · **B** binding, not enforced
(future contract) · **C** how it works · **D** history · **E** wrong reader ·
**F** process.

| Old section | Class | New home | What `CLAUDE.md` keeps |
|---|---|---|---|
| Intro | C | `README.md` (already there) | Part 1 |
| First-Time Setup | E | `docs/QUICKSTART.md` → *Local Development Setup* (new "What to decide first" step). `tests/test_data_source_vocabulary.py` retargets to it. | Routing row |
| Project Structure | C | `docs/architecture.md` → *Top-Level Module Map* (the two trees are merged into one) | Routing map |
| Where instances run | B+C | `docs/ecosystem-map.md` → *Pattern C* (already complete) | Hard rule |
| extract.duckdb contract, diagram, source modes | C | `docs/architecture.md` → *extract.duckdb Contract*, *Data Sources* (Databricks materialize note added); `agnes-connectors` skill | Routing row |
| Remote engine dispatch (`src/remote_engines.py`) | C | `docs/architecture.md` → new *Remote query engines* | Routing row |
| `_remote_attach`, registry gate, `sync_state.key_kind` | A+C+D | `docs/architecture.md` (already more detailed); `token_env=''` path added there | Routing row |
| Semantic layer | A+B+C | `docs/semantic-layer.md` (complete; validator disambiguation sentence added) | Routing row |
| Agent profiles & agent-as-API | A+C | `docs/agents.md` → new *Agent profiles: authority model* | Routing row |
| Artifacts (both copies) | A+C | `docs/artifacts.md` → *Invariants* (complete) | Hard rule + row |
| Session analysis | C+B | `docs/session-analysis.md` (complete) | Routing row |
| Configuration | C | `docs/CONFIGURATION.md` (complete) | Routing row |
| Development: setup, extras, `uv lock`, frontend | B+C | `CONTRIBUTING.md` → *Dependencies* (extras rule; resolves the `.[dev,server]` contradiction) and *Frontend toolchain* | Commands |
| Development: docs-only changes, CI scope, lanes, venv, worker cap, one lane per machine | B+F | `CONTRIBUTING.md` → *Test lanes* (new paragraphs: documentation-only diffs, what CI treats as docs-only, why `connectors/` and an activated venv) | Commands |
| Writing tests: `shared_app` | A | `tests/conftest.py` docstring + `CONTRIBUTING.md` → *Testing conventions* (snippet) | Hard rule |
| Parallel Claude Code worktrees | C+F | `CONTRIBUTING.md` → *Dev workflow* → new *Parallel worktrees* (also the home of the shared-stash rule) | Hard rule (shared local state) |
| Local sync & Claude Code hooks | E+C | `docs/initial-workspace-override.md` → *What Agnes installs…* (hooks), `docs/architecture.md` → *Distribution* (pull/push), `docs/RBAC.md` (data-package manifest line) | — |
| Business Metrics | E+C | analyst paragraph: already in every analyst surface; import/`--prune`: `docs/semantic-layer.md` | — |
| Querying Agnes data — agent rails | E | `cli/skills/agnes-data-querying.md` (already the delivered copy; PR 1 adds the three things only the root text had: `--scope auto`, `server_only`, the ~1 GB estimate trigger); developer-facing behaviour: `docs/admin/query-modes.md` (multi-table push-down and cross-engine refusal added) | Routing row for the analyst prompt surfaces |
| Hybrid Queries | C+E | `docs/DATA_SOURCES.md` (already verbatim) | — |
| Marketplace, Library | B+C | `docs/marketplace.md`, `docs/cli-library.md` (single-derivation invariant added) | Routing rows |
| Access control, table access policies | A+C | `docs/RBAC.md`, `docs/table-access-policies.md`, `agnes-rbac` skill | Hard rule + row |
| Extensibility: data sources, auth, web pages, SPA, visual standard, data apps | A+B+C | `agnes-connectors`; `docs/architecture.md` → *Authentication*; `agnes-conventions` → `web-page.md`, `design-system.md`; `docs/frontend-spa.md`; `docs/architecture.md` → *Hosted Data Apps* | Hard rule + rows |
| Key Implementation Details (schema, orchestrator, connectors, LLM cost, config loading) | C+B | `docs/architecture.md`, `agnes-orchestrator`, `docs/observability.md` (pricing invariant stated there) | Routing rows |
| Files not to modify, ws_gateway/jira history | B+D | `agnes-connectors` → *Stable infrastructure* (holds the `file_lock.py` rule and the "`transform.py` is sensitive" caveat); the ws_gateway history is dropped (it is in git and in `agnes-orchestrator`) | Routing row |
| Release process | A+F+D | `docs/RELEASING.md`, `changelog.d/README.md`, `agnes-release-process` (all complete) | Hard rule + *Landing a PR* |
| Specialized agents, skills & commands | C | `.claude/` frontmatter; a compact table stays | Tools table |
| Security invariants | A+B | `agnes-conventions` → `security.md` (complete) | Hard rule |
| Audit catalog and posture | A | `agnes-conventions` → `audit.md` + `CONTRIBUTING.md` sync-map (complete) | Hard rule |
| Customer-specific content | B | `CONTRIBUTING.md` → new *Shipped content* section (the home; reviewer-rules and the dev-workflow step link to it). "Shipped" is defined by the effective `.dockerignore`, including its `!docs/...` negations, and the wheel's includes — not by a blanket "`docs/` is excluded". | Hard rule |
| Command & search UX | A+B | `agnes-conventions` → `command-ux.md` (complete) | Hard rule |
| Issue economy | B+F | `CONTRIBUTING.md` → new *Issue economy* section | Hard rule |
| Dual-backend discipline (A3) | A+B+C | `docs/migrations.md` → *Adding a PG-only feature*, *Extending an existing pair* (missing clauses added: no PG-only optimisation without a DuckDB path; the future-backend note) | Hard rule, keeps the phrase "Dual-backend discipline" that ~100 code comments cite |
| New configuration values and secrets | B | `docs/CONFIGURATION.md` → new *Adding a configuration value or secret* (whole rule, table, exclusions, tier 0, worked example) | Hard rule |
| Git commits & pull requests | F+B+D | `CONTRIBUTING.md` → *Landing a PR* (complete) plus a new *Commits and attribution* paragraph; tracker IDs: `agnes-feedback-triage` (complete); merge queue: `docs/RELEASING.md` (complete) | Hard rule + *Landing a PR* |

Section-name references in `CONTRIBUTING.md`, skills, agents, `AGENTS.md`,
code comments (`connectors/sharepoint/facts_extraction.py`,
`src/artifacts/usage_telemetry.py`), `connectors/bigquery/README.md`,
`docs/planning/configuration-surface-map.md`, `connectors/jira/README.md` and
`.github/workflows/stale-prs.yml` are repointed to the new homes. Code
comments that cite "`CLAUDE.md` → Dual-backend discipline" keep resolving
through the hard rule that carries that phrase; the handful of test comments
that cite "`CLAUDE.md` agent rails" are repointed to the skill.

## Contradictions resolved in PR 1

Only guidance text changes; shipped analyst prompts are out of scope.

1. `agnes-conventions/SKILL.md` routed migrations to "both the DuckDB and
   Alembic ladders", and `agnes-builder.md`'s output contract offered "both
   ladders for an existing pair". Both now say Alembic only, matching
   `references/migration.md` and `docs/migrations.md`.
2. `CONTRIBUTING.md` called `.[dev,server]` fine for development while the
   test lanes need `extraction` and `session-analysis`. The extras rule moves
   into *Dependencies*.
3. The docs-only guard list named `tests/test_ci_docs_only_change.py` and
   omitted `tests/test_verify_syncmap.py`; the source of truth is
   `scripts/ci/ci_scope.py::ALWAYS_RUN`, which the new text links instead of
   copying.
4. "16-job matrix" — CI runs twelve main shards and sixteen Postgres shards;
   the text now names the shards without a count.
5. `docs/RELEASING.md`'s recipe told authors to run the full suite locally;
   it now points to the lanes.
6. `agnes-release-process` named `CLAUDE.md § Release process` as its master
   document; it now names `docs/RELEASING.md`.
7. The support-config worked example claimed `app/support_config.py` reads
   all four values from the environment; it reads settings env-then-yaml and
   secrets env-then-vault. The moved text says that.
8. `agnes-rbac` said the Google sync is nightly; it runs at sign-in (as
   `docs/RBAC.md` says).
9. `CONTRIBUTING.md` pointed back to `CLAUDE.md` for rules it also held
   (ready vs draft, customer content, configuration); it now holds them.

The build team's contract changes with it: `/agnes-build`, the decomposer and
the integrator collected a `claude_md_note` per task and folded them into the
root file, which would regrow it within weeks. The field becomes `doc_notes` (one entry per target file)
aimed at the area's home; the root file changes only when routing does (a new
area, path pattern or hard rule).

## PR 2 — area contracts (separate PR, for decider approval)

Three drafts under `docs/contracts/`, each ≤ 600 words, from the issue's
template: decider + backup (left as `TBD — to be named`), 5–10 numbered
rules, one approved example, legacy exceptions, the check behind each rule
(or "not enforced yet, because…"), open choices.

- `configuration.md` — from the configuration rule (B-class today: no guard;
  the candidate ratchet over `os.environ` reads is listed as an open choice).
- `app-state.md` — A3 (mostly A-class; the unenforced clauses are the
  existing-pair body parity and the DuckDB fallback for optimisations).
- `security.md` — untrusted input, route gating, audit posture, shipped
  content (mixed; the per-instance exposure rule and the rule against
  assigning unsanitized HTML have no repository-wide check).

Plus `docs/contracts/README.md` (template, status vocabulary). Drafts say
they are not binding until a decider approves them. Approval is one atomic
promotion, so a contract never becomes an extra home: the hard rule in
`CLAUDE.md` points at the contract; each previous home
(`docs/CONFIGURATION.md`, `docs/migrations.md`, `security.md`,
`CONTRIBUTING.md` → *Shipped content*) keeps its explanation but replaces its
normative sentences with a link to the numbered contract rule. PR 2 does not need ADRs; `docs/decisions/` is created when the first
decision is recorded.

## Autonomous-run lessons

Lessons from long multi-agent runs held in one maintainer's user-level
configuration move to `.claude/skills/agnes-autonomous-runs/SKILL.md`
(excluded from the image, auto-discovered like the rest of the kit). About
half were already in `CONTRIBUTING.md` or skills; the skill links to those
and keeps only the rest. Where a lesson disagreed with the repo, the repo
wins: the `Co-Authored-By` trailer is accepted here; worktrees come from
`scripts/dev/worktree-spawn.sh`; a red is unproven until it reproduces on an
idle machine (not "after three re-runs"); the merge-queue enqueue policy is
already documented in `CONTRIBUTING.md`.

## Guard

`tests/test_claude_md_router.py`:

- `CLAUDE.md` is at most 220 lines and 20 000 bytes.
- Every relative Markdown link in `CLAUDE.md` and `AGENTS.md` resolves to a
  file, and every `#anchor` on it to a heading of that file (GitHub slug
  rules).
- Every `CLAUDE.md#anchor` link anywhere in the repo's Markdown resolves.
- Every backticked repository path in the file exists (a glob must match
  at least one file; `file::symbol` references are not checked).
- Only git-tracked Markdown is scanned; history trees (`docs/superpowers/`,
  `docs/archive/`, `dev_docs/`, `CHANGELOG.md`) are skipped.

`tests/test_dev_agent_kit.py::test_claude_md_router_lists_kit_components`
keeps pinning the kit names; `tests/test_data_source_vocabulary.py` moves to
`docs/QUICKSTART.md`.

## Risks

- **Open PRs editing `CLAUDE.md`** (#3007, #3000, #2887, #2601, #2579) will
  conflict. The PR body records each one's head SHA and destination, and the
  list is refreshed before landing. Most resolutions are mechanical, but a
  query-engine or sanitizer note changes shipped or security guidance and is
  checked for meaning, not only placement. #3007 also edits the post-edit
  hook, which the tools paragraph names (`scripts/post-edit-quality.sh`, pinned
  by `tests/test_dev_agent_kit.py`): apply the hunk to the new
  home (worktree note → `CONTRIBUTING.md`; user documentation →
  a routing row; sanitizer note → `security.md`; query-engine and truncation
  notes → `cli/skills/agnes-data-querying.md` / `docs/admin/query-modes.md`).
- **CI scope:** `scripts/ci/ci_scope.py` treats root `CLAUDE.md` as read by
  runtime code (any runtime literal `"CLAUDE.md"` matches the generic
  basename), so this PR and every later router edit run the full matrix;
  adding a test file does too.
- **Shipped text:** `CONTRIBUTING.md` and `AGENTS.md` ship in the image like
  `CLAUDE.md`, so the customer-content rule applies to what moves there.
- **Lost context:** mitigated by the map above and by preferring existing
  sections; nothing is deleted without a named home that already says it.

## Follow-ups (not in PR 1)

- The laptop branch of `config/claude_md_template.txt` still says a
  `server_only` table fails under plain `agnes query`; with `--scope auto` it
  falls back server-side. Shipped prompt, drift-tested — its own PR.
- `scripts/ci/ci_scope.py::ALWAYS_RUN` includes `tests/test_document_links.py`,
  which tests chat citations, not Markdown links.
- Four templates still extend `base.html`; no guard stops a new one.
- Exempt root `CLAUDE.md`/`AGENTS.md` from the runtime-reference match in
  `scripts/ci/ci_scope.py`: no runtime code reads the repository-root file,
  so a router edit could run only the docs job.
- About ten code comments cite `CLAUDE.md` rules that no longer exist there
  or never did ("no speculative config knobs", "schema notes"); the
  gardening pass should repoint or delete them.

## Review record

The design was checked by independent reviewers against the repository
before implementation. Accepted and folded in above: the portable "how to use
this file" instruction; carrying the analyst-only facts into the delivered
skill in PR 1 instead of deferring them; changing the build team's
`claude_md_note` contract; repointing code-comment references; defining
shipped content by the effective `.dockerignore`; the PR 2 promotion rule;
precise CI shard naming and the narrower sanitization wording; recording open
PR heads. Also accepted: writing the metrics `--prune` semantics and the pricing
invariant into their homes (they were only in the root file); repointing
prose elsewhere that described root `CLAUDE.md` content (`docs/QUICKSTART.md`,
`docs/local-development.md`, `docs/README.md`); a hard rule for shared local
state across worktrees; a guard that the phrase "Dual-backend discipline"
stays in the router. Declined: scanning explicit HTML anchors in the guard
(the repo has none in the files it checks); dropping the two hard rules that
already have guards (access control, `shared_app`) — a one-line pointer lets
an agent learn the rule before CI fails, which is cheaper than a red run.

A second review round on the implementation found, and the change fixed:
the `doc_note` contract was not passed to builders nor present in the
builder's output contract; the autonomous-runs skill restated rules the
build-team files now hold and told agents to sync branches with `main` on a
schedule the merge-queue rule forbids; the endpoint hard rule overstated the
guard (it accepts any recognised authentication dependency or a documented
exemption); the analyst skill still described the old Storage Read API
push-down; the inbound-link guard matched every file named `CLAUDE.md` and
missed titled and reference-style links; the routing map lacked rows for
`app/chat/`, `services/`, `cli/` and `tests/`. An adversarial completeness
audit of the old file against the new homes found no lost binding rule and a
handful of missing facts (two module names, the `shared_app` snippet, the
review latency, one design link), all added.
