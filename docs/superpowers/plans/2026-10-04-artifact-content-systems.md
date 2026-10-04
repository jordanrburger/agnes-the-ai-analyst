# Artifact Content Systems — Implementation Plan

> **For agentic workers:** implement task by task, in order. Steps use checkbox (`- [ ]`) syntax. Every task is test-first: write the failing test, make it pass, then run the task's verification.

**Goal:** an artifact can carry a **content system**: a versioned guide to its structure and wording (outline, method, voice, checklist). It is independent of the design system. Agents read a fenced brief before writing, write under public section markers, lint the Markdown deterministically, and publish with a pinned ref.

**Architecture:**
- A content system is a Store Item of type `skill`. Its tree holds `content-system.json` (the source of truth) and a `SKILL.md` generated from it.
- Store review, versioning, archive, grants and distribution are reused unchanged.
- Product starters are not Store Items. They ship in the image under the reserved ref namespace `agnes/<slug>@<N>`, built from source plus shared fragments into append-only versions, and reach agents as one built-in skill.
- Artifact versions pin `content_system_ref` together with `content_system_digest`.
- Both `design_system` and `content_system` move to *omit = inherit, explicit clear = remove*.
- Design-system refs become canonical, with a safe backfill.

**Tech stack:** FastAPI, SQLAlchemy/Alembic (PG-only artifact tables), MarkdownIt (the builder's configuration), Typer, MCP foundation tools, Jinja (only existing pages are touched).

**Spec:** `docs/superpowers/specs/2026-10-04-artifact-content-systems-design.md`. Decisions and opposition: issue #3381.

## Global constraints

- No comments in added code. Route, MCP and Typer docstrings are allowed (CLAUDE.md).
- One Alembic revision, `0188_artifact_content_systems.py`, with no `src/db.py` step. The Store tables and their DuckDB twin are not altered.
- No new configuration key and no environment variable. Parser ceilings are code constants in `src/content_systems/schema.py`; quotas are the Store's existing ones.
- Store type stays `skill`. None of the about 30 Store kind enumerations is extended. The subtype is detected by the presence of `content-system.json` in a version's tree.
- Exact error codes:

  | Code | Status |
  |---|---|
  | `content_system_invalid` | 422 |
  | `content_system_unavailable` | 409 |
  | `design_system_unavailable` | 409 |
  | `content_system_not_found` | 404 |
  | `not_available_to_agent_session` | 403, existing |
  | `content_system_too_large` | 413, check input |

- Exact ref grammar:

  | Form | Regex | Notes |
  |---|---|---|
  | starter | `^agnes/[a-z0-9][a-z0-9-]{1,39}@[1-9][0-9]*$` | |
  | Store Item, as stored | `^[0-9a-f]{32}@[1-9][0-9]*$` | |
  | Store Item, accepted on input | `^<synthetic_name>@<n>$` | resolved and stored canonical |
  | design system | `^ds_[A-Za-z0-9_-]+@[1-9][0-9]*$` | slug accepted on input, stored canonical |

- MCP and CLI spell an explicit clear as `clear_design_system` / `clear_content_system` and `--no-design-system` / `--no-content-system`. REST uses JSON `null`, detected through `model_fields_set`.
- A changelog fragment, `changelog.d/artifact-content-systems.md`, with a **BREAKING** bullet for design-system inherit-on-omit.
- Markdown in the web UI is rendered only through `window.AgnesMarkdown.render`.
- No customer or instance names in shipped files, including the starters.

## Review focus (adversarial cases each task must test)

1. A hand-edited `SKILL.md` next to a valid payload is refused at upload, update **and** restore, so review never reads text the checker does not enforce. (Task 3)
2. A content-system tree that also carries a script, an agent or a second skill is refused. (Task 3)
3. A chat-session token cannot create or update a content system: not through the dedicated routes, the generic Store upload, update or restore, nor `store_publish_markdown` over an existing content-system item. A PAT can, and the docs say so. (Task 4)
4. `agnes/<slug>@<N>` can never resolve to a Store Item, and a Store Item can never be named `agnes/…`. (Tasks 2 and 6)
5. A version that omits `content_system` inherits the **base version's** pinned ref and digest, never "latest". The same holds under two concurrent submissions on different bases. (Task 6)
6. The inherited dependency is gone (the Store Item was purged, or the starter version was removed from the manifest, which a test forbids anyway): the publish fails atomically with `content_system_unavailable`, and no row is written. (Task 6)
7. A legacy design-system slug ref whose slug is now held by a system created **after** the version is marked `unresolved` by the backfill and is never rebound. Inheriting it fails with `design_system_unavailable`. (Task 7)
8. A marker or heading inside a fenced code block, an indented code block or a blockquote does not satisfy a section. A duplicate marker or an unknown marker is a finding. (Task 5)
9. A banned phrase inside a longer word does not match. Unicode case and apostrophe variants do match. (Task 5)
10. The check result never says the artifact passed. It names the Markdown source, the digest and the `draft_sha256`. (Task 5)
11. An anonymous public-link `/meta` omits a Store Item content-system ref and keeps an `agnes/` ref. (Task 6)
12. A content system the caller cannot install (hidden and not granted, or blocked by review) cannot be pinned on submit, and is not listed. (Tasks 6 and 8)

---

### Task 1: Payload schema, renderer and starter build

**Files:**
- Create: `src/content_systems/__init__.py`, `src/content_systems/schema.py`, `src/content_systems/render.py`
- Create: `src/content_systems/starters/source/*.yaml` (5 starters), `src/content_systems/starters/fragments/*.yaml`
- Create: `src/content_systems/starters/build/<slug>/v1.json`, `src/content_systems/starters/build/manifest.json`
- Create: `scripts/build_content_system_starters.py`
- Test: `tests/content_systems/test_schema.py`, `tests/content_systems/test_render.py`, `tests/content_systems/test_starters_build.py`

- [ ] **Schema.** `validate_payload(raw) -> dict` raises `PayloadError(findings=[{path, message, code}])`. It implements spec §4:
  - `schema == 1`;
  - required: `purpose`, `sections` (≥ 1) and `checklist` (≥ 1);
  - `presence` in `required | optional | when-earlier-version | when-real-ask`;
  - unique slug-pattern ids; a variant's `adds` refers to sections declared with that `variant`;
  - unknown keys refused;
  - ceilings: sections ≤ 25, method ≤ 12, checklist ≤ 25, banned phrases ≤ 100 (each 2–80 characters), 2,000 characters per text field, serialized payload ≤ 8,192 bytes;
  - canonical serialization `canonical_json(payload)` (sorted keys, UTF-8, no whitespace) and `payload_digest = sha256(canonical_json)`.
- [ ] **Renderer.** `render_brief(payload, *, header) -> str` produces the fixed layout of spec §7. `render_skill_md(payload, *, name, description) -> str` is the frontmatter plus the brief. It must be deterministic: same input, same bytes. It raises if the result exceeds 8,192 bytes.
- [ ] **Starter build.** Source YAML plus fragments are expanded (fragment references resolved, conditional rules kept) into `build/<slug>/v<N>.json`. `manifest.json` lists `[{slug, version, digest}]`.
  - The script refuses to rewrite an existing `v<N>`. A changed source produces `v<N+1>`.
  - Content of the five starters: the outlines and methods in issue #3381, decisions comment §2. Shared fragments: evidence-status labels only for consequential claims; cite what was actually inspected; `changes` only when there is an earlier version; `decisions` only for a real ask; bilingual output only when chosen; no empty sections and no filler; ban filler, never qualified uncertainty.
- [ ] **Tests:**
  - every schema rule, one case each;
  - a canonical-digest stability test;
  - renderer golden snapshots, one per starter;
  - `test_starters_build.py`:
    - (a) running the build into a temp dir equals the committed `build/`;
    - (b) every manifest version present in `git show origin/main:` at the time a release shipped is still present and byte-identical. Implemented as an append-only check against a committed `build/shipped.json` list that only grows;
    - (c) every starter validates;
    - (d) no starter text contains an instance or customer name, using the existing denylist helper if there is one, else a fixed small list.
- [ ] **Verify:** `.venv/bin/pytest tests/content_systems -q`.

### Task 2: Resolver

**Files:**
- Create: `src/content_systems/resolve.py`
- Test: `tests/content_systems/test_resolve.py`

- [ ] `parse_ref(text) -> StarterRef | StoreRef | RefSyntaxError`.
- [ ] `resolve(ref, *, actor) -> ResolvedContentSystem(kind, ref_canonical, digest, payload, header)`:
  - **starter:** read from `build/manifest.json` and the version file. Verify the digest.
  - **Store Item:** look the item up by id, or by `synthetic_name` for input only. Require `type == 'skill'`. Read `versions/v<n>/plugin/skills/*/content-system.json` through the existing store-dir helper. Validate it, and verify its digest against `version_history[n].sha256`. Use the bundle digest the history already records; the payload digest is computed in addition and returned. The actor must be able to install the item: use the same predicate as `user_store_installs_pg.list_for_user`/the Store detail route (approved, own, or granted, and not blocked by review). Extract that predicate into a shared function if it is inline, without changing its behaviour.
  - **errors:** unknown → `content_system_not_found`; not installable → `content_system_not_found` (no existence leak); not a content system or invalid → `content_system_invalid`.
- [ ] `list_available(actor) -> list[ResolvedSummary]` returns the starters plus the installable Store skills whose **live** version is a content system. Detection is cached per `(entity_id, version)` in-process.
- [ ] **Tests:**
  - `agnes/x@1` never queries the Store;
  - a hex id never matches a starter;
  - a hidden, ungranted item → not found;
  - a blocked review → not found;
  - a digest mismatch (bytes altered on disk) → invalid.
- [ ] **Verify:** `.venv/bin/pytest tests/content_systems -q`.

### Task 3: Store integrity: inline guardrail check

**Files:**
- Create: `src/store_guardrails/content_system_check.py`
- Modify: `src/store_guardrails/runner.py` (`run_inline_checks`, line ~114: add the result to `InlineResult` as a new field `content_system`, included in the aggregate pass/fail)
- Modify: `docs/STORE_GUARDRAILS.md` (matrix at ~:104 and "Extending" at ~:476)
- Test: `tests/test_store_guardrails_content_system.py`

- [ ] `check(plugin_dir, type_) -> {"status", "issues"}`:
  - only for `type_ == "skill"` trees that contain a `content-system.json` (anywhere under `skills/`);
  - the payload validates (Task 1);
  - exactly one skill directory;
  - the directory contains only `SKILL.md` and `content-system.json`;
  - no other component in the tree beyond the synthetic `.claude-plugin/plugin.json` the skill bake writes;
  - `SKILL.md` bytes equal `render_skill_md(payload, name=<frontmatter name>, description=<submission description>)`;
  - both files ≤ 8,192 bytes.
- [ ] Find every caller of `run_inline_checks` (create, update, restore, rescan, import-bundle) and confirm each one passes through it, so restore re-checks.
- [ ] **Tests:** a valid tree passes; a hand-edited SKILL.md, an extra file, an extra skill, an oversized payload and an invalid payload each fail with a distinct issue code; restore of an old content-system version re-runs the check.
- [ ] **Verify:** `.venv/bin/pytest tests/test_store_guardrails_content_system.py tests/test_store_guardrails_inline.py tests/test_store_api.py -q`.

### Task 4: Store write routes and chat refusal

**Files:**
- Modify: `app/api/store.py`. Add `POST /entities/content-system` and `PUT /entities/{entity_id}/content-system` next to `from-markdown` (~:2556, ~:2741). They reuse its zip synthesis and delegate to `create_entity` / `_update_entity_locked`.
- Modify: `app/api/store.py` generic `POST /entities` (~:3133), `PUT /entities/{id}` (~:3470), restore (~:4116) and the from-markdown routes. When the uploaded tree **or** the existing item's live version is a content system, apply `deny_non_human(request)`.
- Modify: `app/api/mcp/foundation_tools.py` (`store_publish_markdown` / `store_edit_markdown` / `store_update`). They go through the REST routes, so the refusal reaches them; confirm with a test.
- Modify: `src/audit_posture.py` (two new routes map to the existing `store.entity.create` / `store.entity.update`), `tests/test_documentation_api_triple_surface.py` (CLI pair `agnes content-system publish|update`; MCP `_EXEMPT` with reason "content-system writes are person-only; chat drafts, the person submits")
- Test: `tests/test_store_content_system_routes.py`, `tests/db_pg/test_store_content_system_pg.py`

- [ ] **Request model:** `{payload, name, title?, tagline?, description, access, category?}`. The server renders `SKILL.md`; the client never sends it.
- [ ] **Response:** the usual `StoreEntityResponse`, plus `content_system: {ref_for_version, payload_digest}` once the version exists.
- [ ] **Tests:**
  - person session: creates `pending`, and LLM review is scheduled, as for any skill;
  - chat-scoped token → 403 `not_available_to_agent_session` on all six paths;
  - a PAT succeeds;
  - an update creates `v2`, which waits for review while `v1` keeps serving;
  - the type stays `skill`.
- [ ] **Verify:** `.venv/bin/pytest tests/test_store_content_system_routes.py tests/test_store_api.py tests/test_store_entity_versions.py -q`, then the PG test.

### Task 5: Checker

**Files:**
- Create: `src/content_systems/check.py`
- Modify: `src/artifacts/builder.py`. Expose the configured MarkdownIt factory (`_make_markdown`) under a public name the checker imports. Do not duplicate the configuration.
- Test: `tests/content_systems/test_check.py`

- [ ] `check(payload, markdown, *, ref, digest, variant=None, has_earlier_version=None) -> CheckResult`, per spec §9:
  - token walk over MarkdownIt tokens; markers are recognised only as `html_block` tokens whose content is exactly `<!-- cs:<id> -->`;
  - headings inside `fence`, `code_block` and `blockquote` are skipped;
  - a section spans from its marker to the next one, and text before the first marker is the lead;
  - title fallback for sections without a marker;
  - word counting over `inline` children text in paragraphs, list items and table cells, excluding code;
  - phrase matching over NFKC-normalised, casefolded, apostrophe-folded word tokens, with boundaries;
  - presence rules:
    - `when-earlier-version`: required only if `has_earlier_version` is true; unknown → not required, with an info note;
    - `when-real-ask`: never required, so the checker cannot know;
  - at most 200 findings, with the rest summarised as a count;
  - `status` is `partial` when there are no markers and every section was matched by title (or none was found).
- [ ] **Result fields:** `content_system`, `digest`, `checker_version = 1`, `draft_sha256`, `source = "markdown"`, `status`, `findings`, and `checklist` (echoed, for fencing at the surface).
- [ ] **Input cap:** 200,000 characters → `ContentSystemTooLarge`.
- [ ] **Tests:** review-focus cases 8, 9 and 10; every finding code; the lead budget; the pre-read variant; ambiguous titles; a document without markers; a document that is entirely a code block.
- [ ] **Verify:** `.venv/bin/pytest tests/content_systems -q`.

### Task 6: Artifact plumbing: content-system ref and inherit semantics

**Files:**
- Create: `migrations/versions/0188_artifact_content_systems.py`:
  - `artifacts.content_system_ref`;
  - `artifact_versions.content_system_ref`, `artifact_versions.content_system_digest`;
  - `artifact_versions.design_system_ref_state` (`resolved | unresolved | NULL`);
  - the design-system backfill of Task 7 runs in this revision as data migration steps.
- Modify: `src/models/artifacts.py` (~:108, ~:203)
- Modify: `src/repositories/artifacts_pg.py` (column lists, version insert ~:1046, `update_settings_in`)
- Modify: `src/artifacts/service.py`:
  - `create` (~:558); `submit_version` (~:930) gets new params `content_system_ref`, `clear_content_system`, `clear_design_system`, all omittable;
  - `_write_version` (~:612) persists the resolved refs on the version row and mirrors HEAD's onto the artifact. It replaces the "live version without a design system clears it" branch at ~:742-746;
  - a new `_resolve_refs(base_row, requested)` implements spec §6.2;
  - `validate_version_input` (approval dry run) uses the same function.
- Modify: `src/artifacts/errors.py`: `ContentSystemInvalid`, `ContentSystemUnavailable`, `DesignSystemUnavailable`, wired into the existing error-to-HTTP map.
- Modify: `app/api/artifacts.py`: `ArtifactCreate` (~:175) and `VersionSubmit` (~:194) get `content_system: str | None`. Omitted vs `null` is read from `model_fields_set` for both refs and passed through (~:590, ~:732).
- Modify: `app/api/collections.py` (~:2924, ~:2988) and `app/api/chat_session_files.py` (~:1808, ~:1905): pass `content_system` through on create. These are first versions, so omit means no binding.
- Modify: `app/api/artifacts_models.py`: `content_system_ref` on the artifact and version outputs (~:136, ~:245).
- Modify: `app/api/artifacts_reader.py` `_meta_payload` (~:787). Add `content_system`: always for `agnes/` refs; for a Store Item ref only when `ctx.actor is not None`.
- Modify: `app/chat/approval_preview.py` (~:162, ~:684, ~:714-730, ~:895, ~:952). Show inherit / replace / clear for both refs, and fix the docstring that says omit clears.
- Test: `tests/artifacts/test_service_content_system.py`, `tests/db_pg/test_artifacts_content_system_pg.py`, `tests/test_artifacts_meta_content_system.py`, `tests/test_chat_approval_preview.py` (extend)

- [ ] **Tests:**
  - review-focus cases 5, 6, 11 and 12;
  - create with a starter ref;
  - create with a Store Item ref by synthetic name → stored as id, plus the digest;
  - a version omitting the field → inherits from its base, not from HEAD, when HEAD differs: create v1 with A and v2 with B, then submit on base v1 → A;
  - explicit null → cleared, and the document bytes are unchanged;
  - a dangling inherited ref → 409 and no rows;
  - the approval preview shows "inherited".
- [ ] **Verify:** `.venv/bin/pytest tests/artifacts tests/test_artifacts_api.py tests/test_chat_approval_preview.py -q`, then `tests/db_pg/test_artifacts_api_pg.py` and the new PG test.

### Task 7: Design-system ref fixes

**Files:**
- Modify: `src/artifacts/service.py` `_check_design_system_ref` (~:3108). Return the canonical `ds_<id>@<n>`; callers store the return value. The `_DS_REF_RE` input grammar is unchanged.
- Modify: `migrations/versions/0188_artifact_content_systems.py`. Backfill, for each `artifact_versions` row whose `design_system_ref` is not already `ds_…`:
  - if `design_systems.slug = <ref slug>` and that system's `created_at <= version.created_at`, rewrite to `ds_<id>@<n>` with `state='resolved'`;
  - otherwise set `state='unresolved'` and keep the string;
  - then recompute `artifacts.design_system_ref` from HEAD;
  - Downgrade restores nothing it cannot know. It drops the columns and leaves canonical refs, which are still valid input.
- Modify: `src/artifacts/designs.py:18` docstring (`artifacts.design_systems.*`), `docs/api-reference.md` (~:4116, same path).
- Modify: `app/chat/profiles.py` (~:402-407, ~:463, ~:525, ~:580). Replace "re-send its `design_system`" with the inherit rule, and add the trusted content-system rule from spec §7.
- Modify: `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-publisher/SKILL.md` (resend rule ~:226-251) and `references/design-systems.md` step 7.
- Modify: `app/api/mcp/foundation_tools.py` `artifact_update` docstring (~:7425-7433) and the `design_system_get` docstring bug (~:8709, "bare slug/id": the `@<n>` is required).
- Modify: `cli/commands/artifact.py` (~:224, ~:316). Add `--no-design-system`, mutually exclusive with `--design-system`.
- Modify: `app/web/static/js/artifacts.js` (~:188). This is a create, so `null` stays correct; there is no version-upload path in the web UI to change. Verify that, and add a test asserting it.
- Test: `tests/db_pg/test_design_system_ref_backfill_pg.py`, `tests/artifacts/test_service.py` (extend), `tests/test_chat_profiles.py` (extend: assert the old resend sentence is gone and the trusted rule is present)

- [ ] **Tests:**
  - review-focus case 7;
  - a slug ref with an older system → resolved to the id;
  - a slug ref that would now rebind → unresolved, and inheriting it → 409 `design_system_unavailable`;
  - submit with a slug → stored as the id;
  - omit on a new version → inherits (previously it cleared).
- [ ] **Verify:** `.venv/bin/pytest tests/artifacts tests/test_chat_profiles.py tests/cli/test_artifact_cli.py -q`, then the PG backfill test against a seeded DB.

### Task 8: Read surfaces: REST, MCP, CLI

**Files:**
- Create: `app/api/content_systems.py`, a router `/api/content-systems` behind `require_artifacts_enabled`:
  - `GET ""` → `list_available(actor)`, paginated (`limit` ≤ 100, `cursor`);
  - `GET /{ref:path}` → meta plus `brief` wrapped by `fence_untrusted`, plus `{notice, untrusted: true, provenance}`;
  - `POST /check` → `{content_system, markdown, variant?, base_version_exists?}` → `CheckResult` with the checklist fenced.
- Modify: `app/main.py` (router registration next to the design-systems routers ~:693), `app/api/mcp/foundation_tools.py`:
  - `content_system_list`, `content_system_get`, `content_system_check`, read-only, added to `FOUNDATION_TOOL_NAMES` (~:952) and the artifact tool group (~:1189);
  - `content_system` / `clear_content_system` / `clear_design_system` on `artifact_create` / `artifact_update` (~:7310, ~:7395).
- Create: `cli/commands/content_system.py`, `agnes content-system list|show|check|publish|update`:
  - `show` and `check` fence by default, with `--raw` and `--json` exactly as `agnes artifact read` (`cli/commands/artifact.py:720-785`);
  - `publish` / `update` call the Task 4 routes;
  - mounted in `cli/main.py` (~:89, ~:482).
- Modify: `cli/commands/artifact.py`: `--content-system`, `--no-content-system`.
- Modify: `src/audit_events.py` (`content_system.read`), `src/audit_posture.py` (the three routes and three tools; `check` exempt as a read with no stored effect, using the closed-vocabulary reason that fits — check the vocabulary in `src/audit_posture.py` and pick, do not invent), `tests/test_documentation_api_triple_surface.py` (`_COHORT` entries for list/get/check ↔ CLI/MCP).
- Test: `tests/test_content_systems_api.py`, `tests/test_content_systems_mcp.py`, `tests/cli/test_content_system_cli.py`, `tests/db_pg/test_content_systems_api_pg.py`

- [ ] **Tests:**
  - list shows the five starters plus an approved Store content system, and not a hidden one;
  - get fences, and `--raw` does not;
  - check returns `draft_sha256`, and 413 above the cap;
  - artifacts disabled → 404 `artifacts_disabled`;
  - DuckDB app-state backend → the typed 501, once a PG-only repository is resolved.
- [ ] **Verify:** `.venv/bin/pytest tests/test_content_systems_api.py tests/test_content_systems_mcp.py tests/cli/test_content_system_cli.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q`.

### Task 9: Built-in skill, Library badge, web touches

**Files:**
- Create: `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-content-systems/SKILL.md` and `references/<slug>.md`. Both are generated by `scripts/build_content_system_starters.py`; a test asserts they equal a fresh render.
- Modify: `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-publisher/SKILL.md` (a routing row for content systems; the loop in spec §7), `.claude-plugin/marketplace.json` (plugin `version` bump, description mentions content systems).
- Modify: `app/library_model.py`. For Store skill rows, add `content_system: true` when the live version carries a payload, using the Task 2 cached detection, and render a "Content system" badge in the row and the detail page (`library.html`, `macros/_detail.html` ~:764). No new kind and no new section.
- Modify: `app/web/templates/artifacts.html` (~:727-738) and `app/web/static/js/artifacts.js` (~:128, ~:188). Add a "Content system" select fed by `GET /api/content-systems`, labelled "Records which content system this document follows".
- Modify: the Store item detail template for a content-system item. Show the rendered outline through `AgnesMarkdown.render`.
- Test: `tests/test_builtin_marketplace.py` (extend), `tests/test_library_model.py` (extend), `tests/test_artifacts_web.py` (extend), `tests/test_web_library_store_entities.py` (extend)

- [ ] **Verify:** the tests above, plus `tests/test_design_system_contract.py` and `tests/test_web_nav_user_parity.py`.

### Task 10: Starter design systems become visual only

**Files:**
- Modify: `docs/examples/design-systems/*.json` (10 files). Rewrite `guidance` to keep layout grid, typography, colour, charts, diagrams and components, and remove composition rules (order of sections, what leads, what to write). Record the removed rules per file in the PR description.
- Modify: `app/api/design_systems.py` import-examples (~:410-440). Add an upgrade step: for an existing slug whose head bundle `bundle_sha256` is in `docs/examples/design-systems/shipped-digests.json` (the digests of every previously shipped bundle, created in this PR from the current files), add the new bundle as a new version. Report it as `upgraded`; report a slug owned by someone else as `conflicts`, never as skipped.
- Modify: `app/web/static/js/artifacts.js` (~:288). Show upgraded and conflicts.
- Test: `tests/artifacts/test_example_design_systems.py` (extend: guidance has no section-order rules, a fixed phrase list), `tests/test_design_systems_import_examples.py`, `tests/db_pg/test_design_systems_import_examples_pg.py` (extend: upgrade only on an exact digest match; an edited system untouched)

- [ ] **Verify:** the tests above.

### Task 11: Docs, glossary, changelog

**Files:**
- Modify: `docs/artifacts.md`. Add a "Content systems" section after "Design systems" (~:1875), and update the design-system section for inherit-on-omit and canonical refs.
- Modify: `docs/api-reference.md`, `docs/STORE_GUARDRAILS.md` (Task 3 already), `docs/marketplace.md` (a content system is served as a skill), `app/user_docs/artifacts.md`, `app/user_docs/skills-and-plugins.md`.
- Modify: `GLOSSARY.md`, section Artifacts:
  - **Design system**, _Avoid_: theme, template, brand kit (as the name);
  - **Content system**, "a versioned guide to a document's structure and wording", _Avoid_: template, recipe (taken: SQL recipes), writing style, playbook.

  Store section: a Store Item may be a content system (a skill subtype).
- Create: `changelog.d/artifact-content-systems.md`. Under Added: content systems. Under Changed: **BREAKING** design system inherits on omit, plus canonical refs. Under Fixed: design-system refs could rebind after a slug was reused; the docstring config path.
- Regenerate: `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, the Codex kit if a skill changed (`scripts/dev/sync_codex_kit.py`).
- [ ] **Verify:** `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_codex_kit.py tests/test_openapi_snapshot*.py -q`; `pnpm --dir web check`.

### Task 12: Whole-change verification

- [ ] `source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
- [ ] `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`
- [ ] `tests/db_pg/test_endpoints_smoke.py` (both backends; DuckDB answers the typed 501 for the new routes).
- [ ] `/agnes-review` on the diff, then the GPT Astra code review (product owner), then the PR.

## Sizing

| Area | Lines, approx. |
|---|---|
| New code | 1.6k |
| Tests | 1.8k |
| Starters (source and build) | 0.6k |
| Docs | 0.4k |
| Touched files | about 40 |

The heaviest risk is Task 6 and Task 7: one transaction path in `_write_version` now resolves two refs from the base version.

## Out of scope (recorded)

- A picker in the web chat composer.
- Further starters.
- Admin telemetry per content system.
- Storing check summaries.
- A model-graded checklist.
- A catalog page or editor.
- Content-system writes from chat.
