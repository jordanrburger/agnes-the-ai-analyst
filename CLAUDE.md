# Agnes — AI Harness

Agnes is a source-available, self-hosted AI harness for organizations: governed
data access, agent profiles with a public agent API, a skills marketplace,
corporate memory, hosted data apps and agent surfaces (web chat, Slack,
Telegram, MCP, CLI). Product overview: [`README.md`](README.md). Direction,
scale and non-goals: [`docs/product/vision.md`](docs/product/vision.md). All
documentation: [`docs/README.md`](docs/README.md).

This file is for agents changing this repository. It holds the rules that
apply everywhere and tells you where each area's rules live; it does not
restate them. Analysts querying Agnes data get their guidance from the
workspace prompt and `cli/skills/agnes-data-querying.md`, not from here.

**How to use it.** Before editing an area, read the file the map below links
for it and the rows of the [`CONTRIBUTING.md`](CONTRIBUTING.md#sync-map)
sync-map your change touches. They are plain Markdown and apply with any
agent; the Claude Code hook and skills are conveniences, and the checks below
run without them. Where a rule can be enforced it lives in code or a test;
prose covers only what is not enforced yet.

## Rules every code change follows

Each line: the rule, why, and what enforces it. "Review" means no check
exists yet and a reviewer holds the line; reviewers, including Devin through
[`REVIEW.md`](REVIEW.md), treat a violation as blocking (rule 13 is partly advice).
Existing code is not precedent: a neighbour that breaks a rule is the thing to
migrate, not the pattern to copy, and a mistake corrected twice is fixed in
structure (a type, a guard in CI) before it becomes another rule —
[`CONTRIBUTING.md`](CONTRIBUTING.md#existing-code-is-not-precedent), [paved paths](REVIEW.md#4-paved-paths),
[fix in structure](CONTRIBUTING.md#a-repeated-mistake-is-fixed-in-structure-not-in-prose).

1. **On-prem parity.** The same code runs on the managed cloud fleet and on a
   customer's own infrastructure, so a new dependency on a cloud provider's own
   service needs explicit approval first and the PR says how on-prem gets the
   feature — `scripts/verify_syncmap.py` warning + review ·
   [`CONTRIBUTING.md`](CONTRIBUTING.md#cloud-agnostic-by-default--on-prem-parity).
2. **No comments in code.** Added or changed lines carry no comments, `TODO`s
   or commented-out code; the why goes in the PR description —
   `scripts/verify_syncmap.py` warning + review ·
   [`CONTRIBUTING.md`](CONTRIBUTING.md#no-comments-in-code).
3. **Changelog.** A user-visible change adds one `changelog.d/<slug>.md`
   fragment and never edits `CHANGELOG.md`, so parallel PRs do not conflict —
   `tests/test_changelog_integrity.py`, `scripts/verify_syncmap.py` · [`changelog.d/README.md`](changelog.d/README.md).
4. **App-state is Postgres-only for new work** (Dual-backend discipline, A3).
   A new repository is `src/repositories/<name>_pg.py`, a schema change is an
   Alembic revision, an existing DuckDB↔Postgres pair changes on both sides in
   the same PR, and repositories are reached through their `*_repo()` factory —
   registry and schema ratchets, `tests/test_backend_split_guard.py` · [`docs/migrations.md`](docs/migrations.md#adding-a-pg-only-feature-post-a3).
5. **Configuration is changed live.** A new setting is an `instance.yaml` key
   and a new secret a vault row, both read on every call, so an admin changes
   them without a restart; no new environment variable —
   `scripts/verify_syncmap.py` warning + review ·
   [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret).
6. **Untrusted input** (HTTP, uploads, `extract.duckdb`, marketplace repos,
   chat messages, URLs) follows the security playbook, because these inputs
   reach SQL, HTML, templates and the filesystem — partly `tests/test_security_audit_20260724.py` ·
   [`security.md`](.claude/skills/agnes-conventions/references/security.md).
7. **Every route has an explicit authorization policy** — `require_admin`,
   `require_resource_access`, a plain authenticated dependency for
   self-service routes, or a documented exemption — and declares its audit
   posture, so access and audit coverage are decided per route — `tests/test_route_auth_guard.py`,
   `tests/test_audit_catalog.py`, `tests/test_audit_route_posture.py`, `tests/test_audit_read_posture.py` ·
   [`agnes-rbac`](.claude/skills/agnes-rbac/SKILL.md), [`audit.md`](.claude/skills/agnes-conventions/references/audit.md).
8. **Coupled surfaces change together** (DuckDB↔Postgres pairs, REST × CLI ×
   MCP, docs, smoke), per the sync-map, because a half-changed surface ships a
   silent gap — `scripts/verify_syncmap.py` plus review · [`CONTRIBUTING.md`](CONTRIBUTING.md#sync-map).
9. **Nothing customer-specific in shipped files.** Everything `.dockerignore`
   keeps reaches every customer, including this file — review by
   `agnes-reviewer-rules` · [`CONTRIBUTING.md`](CONTRIBUTING.md#shipped-content).
10. **Read and find surfaces** default to scope auto, label the result's
   origin and take `--scope` as the only override, so every command behaves
   alike — `scripts/verify_syncmap.py`, `tests/test_mcp_tool_parity.py` ·
   [`command-ux.md`](.claude/skills/agnes-conventions/references/command-ux.md).
11. **A new page is React:** one archetype from `web/src/patterns/`, slots from the
   catalogue, so pages of one kind look and behave alike; read `web/src/patterns/README.md`
   before planning. `base_page.html` / `base_ds.html` and `--ds-*` tokens only for pages
   still on Jinja — `web/src/patterns/archetype-guard.test.ts`, `web/src/patterns/catalogue-coverage.test.ts`,
   `tests/test_design_system_contract.py` · [`web-page.md`](.claude/skills/agnes-conventions/references/web-page.md), [decisions](.claude/rules/frontend-decisions.md).
12. **Artifact data settings and versions** go through `ArtifactsService`,
    because that is where the approved-author gate lives — `tests/test_artifacts_invariants.py` ·
    [`docs/artifacts.md`](docs/artifacts.md#invariants).
13. **Tests are the exception, not the default.** A change is verified by running it; a new
    test is basic coverage of a new or uncovered feature or one of five named exceptions, named
    in the PR, and API tests share `shared_app` / `seeded_app`; the rest is advice —
    `tests/test_test_value_ratchet.py` (banned kinds), `tests/test_shared_app_contract.py` · [`CONTRIBUTING.md`](CONTRIBUTING.md#tests-are-the-exception-not-the-default).
14. **Fleet reach.** A change to `infra/modules/customer-instance/`, the VM startup script or
    the release channels reaches every fleet instance once adopted; Keboola's own instances
    live in a separate infra repository. Without access to the repository that defines an
    instance, ask its operator — review · [`docs/ecosystem-map.md`](docs/ecosystem-map.md) → *Pattern C*,
    [Keboola's own instances](docs/ecosystem-map.md#keboolas-own-instances-keboolaagnes-infra-keboola).
15. **Fix or close, don't spawn issues.** Something noticed in passing is
    fixed now, closed as moot after an audit, or recorded in the PR
    description — review · [`CONTRIBUTING.md`](CONTRIBUTING.md#issue-economy).
16. **Shared local state.** Worktrees of one checkout share `data/`, `.venv`
    and the git stash stack, so one session at a time writes DuckDB state
    (`agnes pull`, `agnes push`, migrations) and nobody uses a bare
    `git stash` — review · [`CONTRIBUTING.md`](CONTRIBUTING.md#parallel-worktrees).
17. **Domain words come from `GLOSSARY.md`.** A term a user, admin or API caller
    sees uses the glossary's word, and a change that introduces, renames or
    redefines one updates the glossary in the same PR, so one concept keeps one
    name — review · [`agnes-domain-language`](.claude/skills/agnes-domain-language/SKILL.md).
18. **AI attribution** is the `Co-Authored-By` trailer and the Claude Code PR
    footer, nothing else — review · [`CONTRIBUTING.md`](CONTRIBUTING.md#commits-and-attribution).
19. **New features ship behind a rollout switch.** A change a user, admin or agent can newly
    see or use, or that changes an existing capability, is gated by a `Switch` with
    `purpose="rollout"`, `default=False`, an `issue` and an `introduced` date, decided before
    the first line is written, so it reaches every instance only once it has proven itself —
    `tests/test_switches.py` (registry fields), backlog lint F5, review (whether the feature
    is gated) · [`CONTRIBUTING.md`](CONTRIBUTING.md#new-features-ship-behind-a-rollout-switch),
    [`docs/feature-flags.md`](docs/feature-flags.md#lifecycle-of-a-feature-switch).
20. **Images come from our private registries.** Every image a component, instance, CI
    job or development environment pulls comes from `agnes-upstream`, `agnes-releases` or
    another private Keboola registry, never a public one; a public image is allowed on a
    branch only until the merge, which needs an automatic way to make a bumped version
    available (preferred: the agnes-fleet release and platform manifests), and a manual
    copy needs the person's approval — review ·
    [`CONTRIBUTING.md`](CONTRIBUTING.md#container-images-come-from-our-private-registries),
    [`docs/container-images.md`](docs/container-images.md).

## Where the rules for each area live

Read the linked file before changing the area.

| You are changing | Read |
|---|---|
| `connectors/**`, the `extract.duckdb` contract, a new data source | [`agnes-connectors`](.claude/skills/agnes-connectors/SKILL.md), [`connector.md`](.claude/skills/agnes-conventions/references/connector.md), [`docs/architecture.md`](docs/architecture.md#extractduckdb-contract). `connectors/jira/file_lock.py` is stable infrastructure: leave it alone. A SharePoint test tenant: [`sharepoint-test-tenant`](.claude/skills/sharepoint-test-tenant/SKILL.md) (explicit only). |
| `src/orchestrator.py`, `src/db.py`, `_remote_attach`, `sync_state` | [`agnes-orchestrator`](.claude/skills/agnes-orchestrator/SKILL.md), [`docs/architecture.md`](docs/architecture.md#syncorchestrator), [`_remote_attach` gate](docs/architecture.md#_remote_attach-table-optional), [`remote-table-support.md`](.claude/rules/remote-table-support.md) |
| Remote query routing (`src/remote_engines.py`, `app/api/query.py`, `connectors/databricks/remote.py`) | [`docs/architecture.md`](docs/architecture.md#remote-query-engines), [`docs/admin/query-modes.md`](docs/admin/query-modes.md) |
| `src/repositories/**`, `src/db_pg.py`, `migrations/**` | [`repo-parity.md`](.claude/skills/agnes-conventions/references/repo-parity.md), [`migration.md`](.claude/skills/agnes-conventions/references/migration.md), [`docs/migrations.md`](docs/migrations.md) |
| `app/api/**`, `app/auth/**`, a new `ResourceType` | [`agnes-rbac`](.claude/skills/agnes-rbac/SKILL.md), [`endpoint-rbac.md`](.claude/skills/agnes-conventions/references/endpoint-rbac.md), [`audit.md`](.claude/skills/agnes-conventions/references/audit.md), [`docs/RBAC.md`](docs/RBAC.md) |
| Row-level table policies | [`docs/table-access-policies.md`](docs/table-access-policies.md) |
| A setting, secret or feature switch | [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret), [`docs/feature-flags.md`](docs/feature-flags.md) |
| Any page or UI (`app/web/templates/**` is for pages still on Jinja) | first the pattern catalogue [`web/src/patterns/README.md`](web/src/patterns/README.md), then [`web-page.md`](.claude/skills/agnes-conventions/references/web-page.md), [`ui.md`](.claude/skills/agnes-conventions/references/ui.md) (edits are gated on reading it), and the UX principles indexed in [`ux-principles.md`](.claude/rules/ux-principles.md) (change one with [`agnes-ux-principles`](.claude/skills/agnes-ux-principles/SKILL.md)) |
| `web/**` (React pages; a page's two heads are the `mirror` and `staged` records in `web/pages/`) | [`web/src/patterns/README.md`](web/src/patterns/README.md), [`frontend-patterns.md`](.claude/rules/frontend-patterns.md), [`frontend-decisions.md`](.claude/rules/frontend-decisions.md), [`docs/frontend-spa.md`](docs/frontend-spa.md) |
| A change users can see (page, label, CLI command, default), `app/user_docs/**` | the matching page in `app/user_docs/`, same PR — [`docs/user-documentation.md`](docs/user-documentation.md) |
| A CLI command, MCP tool or search box | [`command-ux.md`](.claude/skills/agnes-conventions/references/command-ux.md) |
| `src/artifacts/**`, `app/artifacts/**`, `app/api/artifacts*.py` | [`docs/artifacts.md`](docs/artifacts.md#invariants) |
| Agent profiles, the agent API, delegation | [`docs/agents.md`](docs/agents.md#agent-profiles-authority-model) |
| `app/chat/**` (web chat runtime, sandbox, turns) | [`docs/cloud-chat.md`](docs/cloud-chat.md), [`docs/agents.md`](docs/agents.md) |
| `services/**` (scheduler, Slack and Telegram bots) | [`docs/architecture.md`](docs/architecture.md#services), [`docs/slack-manifest-socket.md`](docs/slack-manifest-socket.md) |
| `cli/**` | [`command-ux.md`](.claude/skills/agnes-conventions/references/command-ux.md), [`docs/cli-library.md`](docs/cli-library.md) |
| `tests/**` | [`CONTRIBUTING.md`](CONTRIBUTING.md#testing-conventions) |
| `src/semantic/**`, semantic models and metrics | [`docs/semantic-layer.md`](docs/semantic-layer.md), [`semantic-layer.md`](.claude/rules/semantic-layer.md), [`semantic-layer-building`](.claude/skills/semantic-layer-building/SKILL.md) |
| `src/session_analysis/**` | [`docs/session-analysis.md`](docs/session-analysis.md), [`session-facet-analysis.md`](.claude/rules/session-facet-analysis.md) |
| `src/data_apps/**`, `services/apps_runner/**` | [`docs/architecture.md`](docs/architecture.md#hosted-data-apps), [`hosted-data-apps.md`](.claude/rules/hosted-data-apps.md) |
| Marketplace ingestion and serving, the Library | [`docs/marketplace.md`](docs/marketplace.md), [`docs/cli-library.md`](docs/cli-library.md) |
| LLM pricing, budgets, telemetry (`src/llm_pricing.py`, `src/observability/**`) | [`docs/observability.md`](docs/observability.md), [`llm-cost-accounting.md`](.claude/rules/llm-cost-accounting.md) |
| The analyst prompt (`config/claude_md_template.txt`, `app/initial_workspace_default/CLAUDE.md`, `cli/skills/**`) | [`CONTRIBUTING.md`](CONTRIBUTING.md#sync-map) (the template rows); analyst query rails live in `cli/skills/agnes-data-querying.md` |
| `infra/**`, the VM startup script, release channels | [`docs/ecosystem-map.md`](docs/ecosystem-map.md) |
| A container image reference (compose, module default, startup or host script, `FROM`, CI job, an image the app pulls) | [`docs/container-images.md`](docs/container-images.md), [`CONTRIBUTING.md`](CONTRIBUTING.md#container-images-come-from-our-private-registries) |
| Setting up an instance for a person | [`docs/QUICKSTART.md`](docs/QUICKSTART.md#what-to-decide-first), [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md), [`docs/ONBOARDING.md`](docs/ONBOARDING.md) |
| How the whole system fits together; a new component, relationship, process, datastore or outside system (update the C4 model in the same PR, then `python3 scripts/c4.py generate`) | [`docs/c4/MODEL.md`](docs/c4/MODEL.md), [`docs/c4/README.md`](docs/c4/README.md), [`docs/architecture.md`](docs/architecture.md) |
| A release, tag or release-cut PR | [`docs/RELEASING.md`](docs/RELEASING.md), [`agnes-release-process`](.claude/skills/agnes-release-process/SKILL.md) |

## Tools for working here

| Need | Use |
|---|---|
| Verify a change before calling it done; prove it in the running app | [`verify-agnes-change`](.claude/skills/verify-agnes-change/SKILL.md), [`verify-agnes-app`](.claude/skills/verify-agnes-app/SKILL.md) |
| Decide whether a change needs a test; delete one with evidence; cut an area's tests down (explicit only) | [`agnes-test-writing`](.claude/skills/agnes-test-writing/SKILL.md), [`agnes-test-pruning`](.claude/skills/agnes-test-pruning/SKILL.md), [`agnes-test-review`](.claude/skills/agnes-test-review/SKILL.md) |
| Review a diff | `/agnes-review` — scope-gated reviewers (incl. `agnes-reviewer-parity`, `agnes-reviewer-ui`) merged by `agnes-review-consolidator` |
| Build a plan in parallel worktrees | `/agnes-build`, which runs `agnes-builder` per task |
| Implement one feature | `agnes-builder` with the [`agnes-conventions`](.claude/skills/agnes-conventions/SKILL.md) playbooks |
| Chart an effort too open to plan | [`agnes-wayfinder`](.claude/skills/agnes-wayfinder/SKILL.md) |
| Run for hours, or coordinate several agents | [`agnes-autonomous-runs`](.claude/skills/agnes-autonomous-runs/SKILL.md) |
| Name, rename or redefine a user-visible concept | [`agnes-domain-language`](.claude/skills/agnes-domain-language/SKILL.md) (`GLOSSARY.md`, `docs/adr/`) |
| Triage user reports; file an issue when filing is justified | [`agnes-feedback-triage`](.claude/skills/agnes-feedback-triage/SKILL.md), [`agnes-backlog`](.claude/skills/agnes-backlog/SKILL.md) |
| Regression-test a release candidate; bring the macOS app up to the web (explicit only) | [`agnes-rc-regression`](.claude/skills/agnes-rc-regression/SKILL.md), [`macos-desktop-parity`](.claude/skills/macos-desktop-parity/SKILL.md) |
| Wait, act or escalate on your own PR (a hook runs it after `git push` and `gh pr create\|ready\|merge`) | [`pr-next-step`](.claude/skills/pr-next-step/SKILL.md): `python3 scripts/dev/pr_next_step.py <N>`, `--watch` in the background on WAIT; a merge-queue ejection: [`merge-queue-babysit`](.claude/skills/merge-queue-babysit/SKILL.md) |
| Find out why PRs are stuck | [`stale-pr-sweep`](.claude/skills/stale-pr-sweep/SKILL.md): `python3 scripts/dev/stale_pr_sweep.py` (`--post` comments each author) |
| Query real Agnes data (any instance) | read `cli/skills/agnes-data-querying.md` before the first query (discovery first, snapshots for remote tables) |

Agents live in `.claude/agents/`, commands in `.claude/commands/`, skills in
`.claude/skills/`. A PostToolUse hook, `scripts/post-edit-quality.sh`, runs
ruff and mypy on every edited Python file.

## Codex and other agents

Codex reads this file through `AGENTS.md`, a symlink to it; the kit it derives
from `.claude/`, setup and the Codex name for each Claude Code tool:
[`docs/codex-development.md`](docs/codex-development.md#what-you-get).

## Commands

```bash
python3 -m venv .venv && source .venv/bin/activate   # keep it activated: tests call host scripts via python3
uv pip install ".[dev,server,extraction,session-analysis]"
uv lock                                               # after changing pyproject.toml; commit uv.lock
python3 scripts/verify_syncmap.py                     # seconds; the sync-map checks no test covers
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q        # the local gate, one to two minutes
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q   # optional: what your diff touches
pnpm --dir web install && pnpm --dir web check        # only when web/ changed
```

A documentation-only diff needs no lane. CI runs the smoke set and the
impacted lane (or a stratified sample) on a PR and the full suite in the merge
queue; a broad local run stops unless `--broad-local`, which is only for
reproducing a CI failure. Details and what CI treats as documentation-only:
[`CONTRIBUTING.md`](CONTRIBUTING.md#test-lanes--what-to-run-locally-and-what-ci-runs).
Parallel sessions: [`CONTRIBUTING.md`](CONTRIBUTING.md#parallel-worktrees).
Running the app locally: [`docs/local-development.md`](docs/local-development.md).

## Landing a PR

1. Open it ready, not draft, once the change, its changelog fragment and your
   lane are done and the person you work for wants it shipped (unsure: leave
   it in draft and ask); ready is what starts the automated review.
2. Arm autofix and auto-merge (`gh pr merge <N> --merge --auto`); after every
   push run `pr-next-step`. A push dismisses the approval until Devin passes
   the new head.
3. Address the review comments; a clean verdict approves an organization
   member's PR, and an outside collaborator's needs a human approval.
4. The merge queue tests `main` + the PR and merges it; never merge `main`
   into a PR because `main` moved.
5. A PR answering a client report names its tracker ID (`Fixes TEAG-…`).
6. After merge, watch the `release.yml` run: success is `smoke-test` green and
   `rollback-on-smoke-fail` skipped; if the rollback fired, investigate its
   tracking issue before any further push.

Detail: [`CONTRIBUTING.md`](CONTRIBUTING.md#landing-a-pr--the-merge-queue-is-the-gate-not-the-review-badge),
[`docs/RELEASING.md`](docs/RELEASING.md#landing-prs-through-the-merge-queue),
[post-merge smoke and rollback](docs/RELEASING.md#releaseyml--auto-build-on-every-push).
