---
name: agnes-conventions
description: Agnes implementation playbooks + non-negotiables. Use when implementing a feature in this repo — adding a data-source connector, REST API endpoint, web page or UI (a React list, detail, form or settings page, or a change to a Jinja page), repository method/repo, or schema migration. Routes to per-task reference playbooks verified against the codebase.
---

# Agnes conventions

The non-negotiables (what must change together) live in `CONTRIBUTING.md` →
**Sync-map**. This skill holds the step-by-step playbooks. Read `CONTRIBUTING.md`
first, then load the one playbook matching your task:

- `references/connector.md` — new data-source connector (the `extract.duckdb` contract)
- `references/endpoint-rbac.md` — new REST endpoint + the correct RBAC gate
- `references/web-page.md` — new web page (React: one archetype, slots from the pattern catalogue `web/src/patterns/README.md`), migrating a Jinja page, or changing a page that is still Jinja
- `references/ui.md` — the UI work procedure for any change under `web/src/`, `app/web/templates/` or `app/web/static/`: read the catalogue, pick the archetype, fill slots from patterns, when nothing fits compose or extend (a new pattern only with the person's approval), status and time vocabulary, tokens, every state, check desktop + phone + dark. **Read it together with `web-page.md` for any UI change.**
- `references/design-system.md` — visual standard for Jinja pages and shared CSS (a React page gets its look from the patterns): `--ds-*` tokens, theme switch (`paper` default, `blue` etc. still supported), the rail chrome (the only layout), accent vocabularies, scoping rules
- `references/repo-parity.md` — new repository (Postgres-only) or a method on an existing DuckDB↔Postgres pair
- `references/migration.md` — schema migration: an Alembic revision (the DuckDB ladder is frozen)
- `references/command-ux.md` — new/changed CLI command, MCP tool, or search surface (scope model, flag vocabulary, error hints, transport parity)
- `references/audit.md` — audit coverage: posture declaration for any new route/job/tool/bot command, action naming, what is exempt, and the six places a new `/api/*` route must touch. **Read whenever a change adds or changes a surface a user or admin can reach.**
- `references/security.md` — handling untrusted input (SQL identifiers, HTML/`innerHTML`, Jinja2 sandboxing, ReDoS, path traversal, secrets on argv/URLs, credential egress, XFF trust, CSRF, infra blast radius). **Read whenever a change touches request/upload/connector/marketplace/message input.**

Four rules apply whatever the playbook — each is blocking in review. They
are summarised in `CLAUDE.md` → *Rules every code change follows*; the full
text is in `CONTRIBUTING.md` → *Cloud-agnostic by default — on-prem parity* and
*No comments in code*, and `docs/CONFIGURATION.md` → *Adding a configuration
value or secret*:

- **On-prem parity** — no new dependency on a cloud provider's own service
  without explicit approval, and the PR names the on-prem outcome: the same
  code path through a portable seam (the default), an on-prem alternative
  behind the same interface, or deliberately unavailable on-prem with a clean
  failure.
- **No comments in code** — added or changed lines carry none; the why goes
  in the PR description.
- **Configuration and secrets** — a setting is an `instance.yaml` overlay key
  editable in `/admin/server-config`, a secret is a vault row; both read on
  every call, never a new env var.
- **New features ship behind a rollout switch** — a `Switch` with
  `purpose="rollout"`, `default=False`, `issue` and `introduced`, decided before
  coding; bug and security fixes, copy, refactors, tooling, tests, docs and an
  additive low-risk improvement exempted with a reason in the PR are not features (`CONTRIBUTING.md` → *New features ship behind a rollout switch*).

A fifth rule, *Tests are the exception, not the default* (`CONTRIBUTING.md`), is
guidance: no new test unless an exception applies; reviewers recommend,
nothing blocks on it.

Each playbook cites `file:line` anchors verified against the current codebase.
