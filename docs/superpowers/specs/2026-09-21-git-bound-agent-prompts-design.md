# Git-bound agent system prompts

**Status:** design
**Date:** 2026-09-21

## Problem

An agent profile's system prompt can be edited in exactly one place: the
`/agents` builder page. There is no CLI path (`agnes agent` has `create`,
`show`, `delete` and no `update`), no file-based path, and no way to review
a prompt change before it reaches a running instance. Operators maintaining
several agents edit prose in a browser textarea and have no diff, no
history beyond the audit log, and no way to promote the same prompt to a
second deployment.

Agnes already solved this problem once, for a different set of prompts. The
Initial Workspace Template (IWT) lets an admin bind the `workspace` and
`install` prompts to files in their own Git repo: the editor goes
read-only, the renderer reads the repo file live, and a commit that moves a
bound file surfaces as drift. Agent prompts were never brought into that
mechanism.

This design extends the existing binding to agent system prompts. It adds
no new sync mechanism, no new repo registration, and no new clone path —
the IWT repo an instance already registers gains an `agents/` directory.

## Scope

**In:** binding an agent profile's `system_prompt` to a file in the
registered IWT repo, with the same editor lockout and drift surface the two
managed prompts already have.

**Out, tracked as separate follow-on tasks:**

1. Binding the `workspace` and `install` prompts — already fully supported.
   Nothing to build; an operator links a repo and flips two toggles.
2. Making `facts-extraction` git-bindable — it holds the binding columns
   already and is refused only by `_GIT_BINDABLE_KINDS` plus the absence of
   a seed path. A contained change, unrelated to agents.
3. Git-driving the server-config overlay. `agnes admin config export|apply`
   already round-trips it; a CI workflow calling `apply` covers it with no
   server-side work. Deliberately push-based, unlike this design — see
   *Rejected alternatives*.

## What already exists

Facts this design builds on, all verified in the tree:

| Thing | Where |
|---|---|
| Managed prompts addressed by `kind`, with `source_mode: editor \| git` | `app/api/prompts.py` |
| `_GIT_BINDABLE_KINDS = {"workspace", "install"}` | `app/api/prompts.py:82` |
| `resolve_prompt(kind, conn) -> (content, source_mode)` — the resolver, including the read-time containment guard | `src/initial_workspace.py:617` |
| `resolve_seed_file(rel_path) -> (path, tier)`, used to validate a bind target against the `iwt` tier | `src/initial_workspace.py:501` |
| `instance_templates` carries `source_mode` / `git_path` / `base_sha` on **both** backends | `src/db.py:1047` (DuckDB v75), `migrations/versions/0022_prompt_source_mode_v75.py` |
| `facts_prompt`: a PG-only repo over `instance_templates` with a distinct key, **no schema of its own**, degrading to "no override" on DuckDB | `src/repositories/__init__.py:613` |
| Drift surface for bound prompts (`diverged_prompts`) on IWT re-sync | `app/api/initial_workspace.py:587` |
| The single render-time read of `agents.system_prompt` | `app/chat/agent_profile.py:726` |

## The constraint that shapes the design

`agents` is a frozen pre-A3 DuckDB↔PG pair, and the DuckDB app-state
migration ladder is frozen: `SCHEMA_VERSION = 124 ==
FROZEN_DUCKDB_SCHEMA_VERSION`, gated by
`tests/test_db_schema_version_frozen.py`. Adding
`prompt_source_mode`/`prompt_git_path`/`prompt_base_sha` columns to
`agents` would require a `_v124_to_v125` step to keep the pair mirrored.
That is forbidden.

The binding therefore lives beside the agent row, not on it — which is what
`facts_prompt` already does for the fact-extraction prompt.

## Design

### Storage

A binding is one `instance_templates` row keyed `agent:<agent_id>`:

| Column | Meaning for an agent binding |
|---|---|
| `key` | `agent:<agent_id>` (the agent's id, not its slug — a slug is unique only per owner and the id is stable) |
| `source_mode` | `editor` (default, current behavior) or `git` |
| `git_path` | repo-root-relative path, e.g. `agents/revenue-analyst.md` |
| `base_sha` | blob sha recorded at bind time, for drift detection |
| `content` | unused for agent bindings; `agents.system_prompt` remains the editor-mode store |

`agents.system_prompt` keeps its current meaning and stays the editor-mode
value **and the fallback**. A binding row is an override pointer, never a
second copy of the prompt. No migration on either backend.

New repo `src/repositories/agent_prompt_bindings_pg.py`, registered
PG-only in `_REGISTRY` per the A3 ratchet, reached through an
`agent_prompt_bindings_repo()` factory. Keys are dynamic, so unlike
`welcome_template` / `claude_md_template` / `facts_prompt` this repo is
addressed by agent id rather than being a fixed-key singleton.

### Resolution

`app/chat/agent_profile.py:726` is the only render-time read of
`system_prompt` and becomes the only resolution point:

```
system_prompt = resolve_agent_prompt(agent_row) or agent_row["system_prompt"]
```

`resolve_agent_prompt` mirrors `resolve_prompt`'s contract exactly,
including its failure modes:

- no binding row, or `source_mode == 'editor'` → `None`; caller uses
  `agents.system_prompt`. Identical to today.
- `source_mode == 'git'`, file present in the clone → file content.
- `source_mode == 'git'`, file absent or outside the clone root → `None`
  **and a warning log**, caller falls back to `agents.system_prompt`. A
  deleted repo file degrades to the last editor value; it never spawns an
  agent with an empty persona.
- DuckDB backend → `RequiresPostgresBackend`, caught and read as "no
  binding", exactly as `connectors.sharepoint.facts_prompt` does. A DuckDB
  instance behaves as it does today.

The read-time containment check (`_is_within`) is repeated here rather than
trusted from bind time — `git_path` comes from the database, and this is
the same defense-in-depth `resolve_prompt` applies.

### API

Four routes under the existing admin prompts surface, all
`Depends(require_admin)` and following the `/api/admin/prompts/*`
precedent, which is classified EXEMPT in
`tests/test_documentation_api_triple_surface.py` (admin web surface, no
analyst CLI/MCP analogue):

```
GET    /api/admin/agents/{agent_id}/prompt-binding   → {source_mode, git_path, base_sha, drifted}
PUT    /api/admin/agents/{agent_id}/prompt-binding   → bind to a git_path
DELETE /api/admin/agents/{agent_id}/prompt-binding   → revert to editor mode
GET    /api/admin/prompts/iwt-files                  → reused unchanged for the picker
```

`PUT` validates the target with `resolve_seed_file` constrained to the
`iwt` tier — the same validation `bind_git` uses, so an admin cannot bind
to a bundled default or to a path the resolver could never read — and
records `base_sha` via `blob_sha`.

**Admin-only, not owner-only.** An agent is owned by a user, but the IWT
repo is instance-level configuration that only an admin registers and
syncs. Binding follows the repo, so it follows admin. An agent's owner
continues to edit their own prompt freely while it is unbound.

### Editor lockout

The agent update path (`app/api/agents_admin.py:661`, where `instructions`
aliases `system_prompt`) rejects a `system_prompt`/`instructions` write
with `409 source_owned` when the agent's binding is `git` — the same status
and the same reasoning the semantic layer uses for a source-owned model.
Every other field on the agent (model, scope, budget, memory mode) stays
editable: only the prompt is repo-owned.

Note the asymmetry this creates, and that it is intended: that route is
owner-scoped (`_load_agent(..., require_owner=True)`), so the `409` is what
the agent's **owner** sees, while only an **admin** can bind or unbind. An
owner who wants their prompt back under their own control asks an admin to
unbind it, exactly as they would for any other instance-level config. The
error body names the bound path so the owner knows where to send a pull
request instead.

The `/agents` builder renders the prompt read-only with a pointer to the
bound path when a binding is active.

### Drift

IWT re-sync already computes `diverged_prompts` by comparing each bound
prompt's live `blob_sha(git_path)` against its recorded `base_sha`. Agent
bindings join that same computation, so a commit that changes a bound agent
prompt is surfaced in the existing admin UI rather than in a new one.

The existing probe iterates a hardcoded two-tuple of `(kind, repo)` pairs,
so this means enumerating the binding rows rather than appending a third
entry. The probe is best-effort and wrapped so that a failure never blocks
a sync — that property must survive the change, since enumerating bindings
is a query and the two fixed repo reads were not.

What drift means here is unchanged and worth restating: a git-mode prompt
re-reads its file live, so what it *serves* is never stale. `base_sha`
answers a different question — did the bound file move under the operator
since they bound it.

### Lifecycle

`instance_templates.key` is a bare string with no foreign key to `agents`,
so a deleted agent would otherwise leave an orphan binding. The agent
delete path deletes the binding row in the same operation. An orphan that
survives anyway is inert — nothing resolves a binding except a live
agent's render path — so this is hygiene, not correctness.

Slug changes cannot strand a binding: the key is the agent id, and slug is
already immutable after creation (`agents_admin.py:651`).

### Repo layout

The registered IWT repo gains one directory. Nothing else about the repo
contract changes:

```
workspace/              ← unchanged: the analyst workspace skeleton
  CLAUDE.md             ← bindable as the `workspace` prompt today
install-prompt/
  template.md.tmpl      ← bindable as the `install` prompt today
agents/                 ← new
  revenue-analyst.md    ← bind an agent's prompt here
  support-triage.md
```

`agents/` sits outside `workspace/`, so its contents are never shipped to
an analyst workspace — only the server reads them. This matches how
`install-prompt/` already lives outside `workspace/`.

## Error handling

| Condition | Behavior |
|---|---|
| Bind to a path absent from the clone | `400`, same validation as `bind_git` |
| Bind while no IWT repo is registered | `409`; the UI disables git mode, mirroring the existing cards |
| Bound file deleted from the repo | Resolver warns, falls back to `agents.system_prompt` |
| Bound file escapes the clone root | Resolver refuses via `_is_within`, falls back, warns |
| Prompt write on a git-bound agent | `409 source_owned` |
| DuckDB app-state backend | Binding routes answer a typed `501` (`requires_postgres_backend`); the render path degrades silently to editor mode |

The `501` needs a `_PG_ONLY_ROUTE_EXEMPTIONS` entry in the parity sweep
with a one-line reason, and `assert_pg_only_exemptions_fail_clean` must
prove the typed body rather than a raw 500.

## Testing

Written test-first, per the repo's TDD convention.

**Resolution** (`tests/test_agent_prompt_resolution.py`): no binding →
editor value; `editor` mode → editor value; `git` mode → file content;
bound file missing → falls back and warns; bound path escaping the clone →
refused; DuckDB backend → degrades to editor value with no traceback.

**API** (`tests/test_agent_prompt_binding_api.py`): auth (401) and admin
(403) gates on all three routes; bind to a valid path records `base_sha`;
bind to an absent path 400s; bind with no IWT registered 409s; delete
reverts to editor mode.

**Lockout** (extends the agent admin tests): `PATCH` with `instructions`
on a git-bound agent → `409 source_owned`; the same request against an
unbound agent still succeeds; a `model`/`scope` patch on a bound agent
succeeds.

**Lifecycle:** deleting an agent removes its binding row.

**Parity:** the PG-only registry entry satisfies
`test_registry_backends_are_symmetric`; the sweep exemption fails clean.

**Guards to re-run:** `scripts/verify_syncmap.py`, then
`--lane impacted`, then `--lane fast` before the push.

## Conventions checklist

- `changelog.d/<slug>.md` fragment, `### Added`.
- New audit action for bind/unbind registered in `src/audit_events.py`
  `CATALOG`, written through `log_safe`; the three routes declare their
  posture in `src/audit_posture.py`.
- No new DuckDB app-state surface: PG-only repo, PG-only `_REGISTRY` entry,
  no `_vN_to_v(N+1)` step, no Alembic revision either (the table and its
  columns already exist).
- Vendor-agnostic: no customer names or hostnames in code, docs, or the PR.
- `docs/initial-workspace-override.md` gains an `agents/` section.

## Rejected alternatives

**Binding columns on `agents`.** The natural model — the binding lives with
the object it governs — and blocked by the A3 freeze as described above.
Reconsider under A4, when the DuckDB ladder is deleted.

**A new PG-only `agent_prompt_bindings` table.** Permitted by the ratchet
and gives a real FK with `ON DELETE CASCADE`, removing the orphan-cleanup
step. Rejected because `facts_prompt` established the lighter pattern for
this exact case — a PG-only repo over `instance_templates` with a distinct
key and no schema of its own — and a migration that buys only cascade
delete is not worth diverging from it. Revisit if bindings grow fields that
do not fit the row.

**A GitHub Action pushing prompts (`agnes agent apply`).** Cheapest to
build and needs no server work. Rejected *for prompts* because the server
already pull-clones the IWT repo, and the server-side binding is what
produces the editor lockout — a push-based path would be a second,
competing mechanism with no lock, so an admin could silently overwrite a
repo-managed prompt in the UI. This reasoning does **not** extend to the
server-config overlay, which has no binding and no lock today; there a CI
workflow calling the existing `agnes admin config apply` is the right tool
and is tracked as follow-on task 3.

**A new `config_sources` subsystem** (registered repo + per-surface
appliers + webhook + scheduled reconcile, generalizing `semantic_sources`).
The original proposal, before the IWT prompt-binding layer was accounted
for. Rejected as redundant: it would rebuild a clone path, a sync trigger,
a drift surface, and an ownership lock that already exist and already work.
If a future surface needs git ownership and cannot ride the IWT repo, this
is the shape to revisit.

## Open question for implementation

`agents/<name>.md` is a convention, not an enforced layout — `PUT` accepts
any repo-relative path that resolves in the `iwt` tier, exactly as
`bind_git` does for the other two prompts. Consider whether the picker
should *suggest* `agents/<slug>.md` the way `PROMPT_SEED_PATHS` supplies
`suggested[kind]` today. Suggesting is cheap; enforcing would break the
symmetry with the existing bind surface and is not proposed.
