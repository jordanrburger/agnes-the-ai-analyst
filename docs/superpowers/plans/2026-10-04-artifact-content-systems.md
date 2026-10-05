# Artifact Content Systems: Implementation Plan (rev 2, approved with conditions)

> **For agentic workers:** implement task by task, in order. Steps use checkbox (`- [ ]`) syntax. Every task is test-first: write the failing test, make it pass, run the task's verification.

**Goal:** an artifact can carry a **content system**, a versioned guide to its structure and wording, independent of its design system. Before that, the artifact ref contract (canonical refs, inherit on omit, an explicit clear, HEAD-consistent artifact refs) is fixed for design systems, and content systems are built on it.

**Delivery: two PRs** (issue #3381, product-owner condition 2).
- **PR 1, design-system ref contract.** Tasks P1-1 to P1-6. Alembic `0188`. Independently useful, it changes behaviour for existing callers, and it ships alone.
- **PR 2, content systems.** Tasks P2-1 to P2-11. Its **own** Alembic revision, the next free number when it is written. A shipped revision is never extended.

**Spec:** `docs/superpowers/specs/2026-10-04-artifact-content-systems-design.md`.
**Decisions, opposition and approval:** issue #3381, comments `5979011343` (product owner), `5979213496` (approval conditions) and `5979252499` (GPT Astra on rev 3).

## Global constraints (both PRs)

- No comments in added code. Route, MCP and Typer docstrings are allowed.
- PG-only artifact tables: Alembic only, no `src/db.py` step. The Store tables and their frozen DuckDB twin are not altered.
- No new configuration key and no environment variable. Parser ceilings are code constants; Store quotas are the existing ones.
- Exact error codes:

  | Code | Status |
  |---|---|
  | `design_system_invalid` | 422, existing |
  | `design_system_unavailable` | 409 |
  | `content_system_invalid` | 422 |
  | `content_system_unavailable` | 409 |
  | `content_system_not_found` | 404 |
  | `content_system_too_large` | 413 |

- The explicit clear is spelled the same way on every surface:

  | Surface | Explicit clear |
  |---|---|
  | REST | JSON `null`, read from `model_fields_set` |
  | MCP | `clear_design_system=true` / `clear_content_system=true` |
  | CLI | `--no-design-system` / `--no-content-system` |
  | Approval preview | "inherited", "replaced" and "cleared" |

- Changelog fragments: `changelog.d/artifact-design-system-refs.md` (PR 1, with the **BREAKING** bullet) and `changelog.d/artifact-content-systems.md` (PR 2).
- No customer or instance names in shipped files, the starters included.

---

# PR 1: design-system ref contract

**Review focus (each one is a test):**
1. A version that omits `design_system` inherits the **base version's** canonical ref, not HEAD's and not "latest". Example: v1 has A, v2 has B, and a submit on base v1 that omits the field gets A.
2. Two concurrent submissions on different bases each inherit their own base's ref.
3. An explicit clear stores `NULL` on the version and leaves the document bytes unchanged.
4. Submitting a slug stores `ds_<id>@n`.
5. Inheriting a ref whose design system or version no longer exists fails with 409 `design_system_unavailable`. No row and no blob is left behind; the reserved row is never created.
6. Inheriting a backfill-`unresolved` ref fails the same way. An explicit value or a clear succeeds.
7. The artifact-level `design_system_ref` always equals HEAD's version ref after:
   - a publish;
   - an out-of-order finalize (an older upload finishing after a newer one);
   - a publish while HEAD is pinned;
   - a pin, an unpin, and a version delete.
8. The backfill rewrites a slug ref only when the design system now holding the slug was created at or before the version. Every other slug ref becomes `unresolved` and keeps its string.
9. MCP `artifact_update` without `design_system` inherits; with `clear_design_system=true` it clears; both flags at once → 422.

### Task P1-1: Migration `0188` and the model

**Files:**
- Create: `migrations/versions/0188_artifact_ds_ref_contract.py`:
  - add `artifact_versions.design_system_ref_state` (`String`, nullable; `resolved | unresolved`, CHECK);
  - data step, for every version row with a non-null ref not matching `^ds_`, rewrite the ref when the slug resolves to a design system whose `created_at <= version.created_at` (state `resolved`), else set state `unresolved`;
  - rows already `ds_…` get `resolved` when the id and version still exist, else `unresolved`;
  - recompute `artifacts.design_system_ref` from each artifact's HEAD version.
  - Downgrade drops the column and leaves canonical refs, which are valid input.
- Modify: `src/models/artifacts.py` (`ArtifactVersion` ~:203): the new column and CHECK.
- Modify: `src/repositories/artifacts_pg.py`: the column in the version column lists, and `reserve_version` (~:1046) accepts `design_system_ref_state`.
- Test: `tests/db_pg/test_artifact_ds_ref_backfill_pg.py`. It seeds design systems and versions at controlled `created_at`, runs the upgrade, and asserts review-focus case 8 and the HEAD recompute.

### Task P1-2: HEAD-consistent artifact ref

**Files:**
- Modify: `src/repositories/artifacts_pg.py` `recompute_head` (~:1366). After seating the head, in **both** branches (the pinned early return and the latest path), set `artifacts.design_system_ref` to the head version's ref, or `NULL` when there is no live version.
- Modify: `src/artifacts/service.py` `_write_version` (~:741-746). Delete the unconditional `update_settings_in(..., design_system_ref=...)`.
- Modify: the fake repo in `tests/test_artifacts_api.py` (`recompute_head` ~:331), so it mirrors the same rule.
- Test: `tests/artifacts/test_service.py`, review-focus case 7. An out-of-order finalize is driven by calling `_write_version` for v3 and then finalising a v2 reservation; a pinned publish uses `set_head`.

### Task P1-3: One generic ref resolver in the service

**Files:**
- Modify: `src/artifacts/service.py`:
  - a sentinel `OMITTED = object()` and a dataclass `RefChange(kind: Literal["omitted","clear","replace"], value: str | None)`;
  - `_resolve_design_system(change, base_row) -> tuple[str | None, str | None]` returns `(canonical_ref, state)`:
    - `replace` → validate and canonicalise (`_check_design_system_ref` now returns the canonical `ds_<id>@n` built from the resolved row's id);
    - `clear` → `(None, None)`;
    - `omitted` with no base (create) → `(None, None)`;
    - `omitted` with a base → take the base row's ref and state. If that is null, return null. If it is `unresolved`, or its system or version no longer exists, raise `DesignSystemUnavailable`.
  - It is written so that PR 2 adds `_resolve_content_system` with the same shape and the same call site, and nothing else changes.
  - `create(...)` and `submit_version(...)` take `design_system: RefChange`. The keyword stays `design_system_ref` for compatibility of internal callers, typed `str | None | RefChange`, where a bare `str` means replace and `None` means omitted. Callers outside the service are migrated in P1-4.
  - `submit_version` resolves against the **base row it already reads** (`_check_base_version`, ~:977), before transaction A, and passes the canonical ref and state to `_write_version`, which stores both on the reserved row.
  - `validate_version_input` (the approval dry run) gains `base_row` and uses the same resolver, so the card shows exactly what the write stores.
- Modify: `src/artifacts/errors.py`: `DesignSystemUnavailable` (409, `design_system_unavailable`, a hint to send a new ref or clear it), wired into the existing error map.
- Test: `tests/artifacts/test_service.py`, review-focus cases 1–6. Replace `test_a_live_version_without_a_design_system_clears_the_artifacts_ref` with its inherit counterpart. Update `test_a_design_system_ref_is_validated_once_at_submit_time`: the slug input is now stored as the id.

### Task P1-4: Surfaces: REST, MCP, CLI, approval preview, other publish paths

**Files:**
- Modify: `app/api/artifacts.py`:
  - `ArtifactCreate` (~:175) and `VersionSubmit` (~:194) keep `design_system: str | None`;
  - the handlers (~:590, ~:732) build the `RefChange` from `model_fields_set` (absent → omitted, `null` → clear, a string → replace);
  - field descriptions document the contract.
- Modify: `app/api/collections.py` (~:2924, ~:2988) and `app/api/chat_session_files.py` (~:1808, ~:1905). These are creates, so an absent field and `null` both mean no binding. Pass the field through as replace when it is a string.
- Modify: `app/api/mcp/foundation_tools.py`:
  - `artifact_create` / `artifact_update` (~:7310, ~:7395) gain `clear_design_system: bool = False`. Both set → raise the same 422 the service uses;
  - the payload sends `design_system: None` only when clearing, and omits the key when inheriting;
  - docstrings say "omit to keep the base version's design system";
  - fix `design_system_get`'s docstring (~:8709): `@<n>` is required.
- Modify: `cli/commands/artifact.py` (~:224, ~:272-289, ~:316): `--no-design-system`, mutually exclusive with `--design-system`; the body carries `"design_system": null` when clearing.
- Modify: `app/chat/approval_preview.py`:
  - payload keys (~:162, ~:895);
  - the dry run (~:684) passes the base row;
  - `_design_system` (~:714-730) reports `{"change": "inherited"|"replaced"|"cleared", "from": …, "to": …}`;
  - fix the docstring that says omit clears.
- Test: `tests/test_artifacts_api.py`, `tests/db_pg/test_artifacts_api_pg.py`, `tests/test_artifacts_mcp.py`, `tests/cli/test_artifact_cli.py`, `tests/test_chat_approval_preview.py`. Each covers omitted / null / value and asserts the stored version row.

### Task P1-5: Callers' instructions

**Files:**
- Modify: `app/chat/profiles.py` (~:402-407, ~:463-464, ~:525, ~:580-589). Replace "re-send its `design_system`" with "a version keeps its base version's design system unless you send a new one or clear it".
- Modify: `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-publisher/SKILL.md` (resend rule ~:226-251, error table ~:338), `references/design-systems.md` step 7 and the "Trust boundary" section, and `agents/artifacts-assistant.md` if it repeats the rule. Bump the plugin `version` in `src/_builtin_marketplace/.claude-plugin/marketplace.json`.
- Modify: `src/artifacts/designs.py:18` docstring path → `artifacts.design_systems.*`.
- Test: `tests/test_chat_profiles.py`. Assert that the old resend sentence is absent and the inherit sentence is present in each profile that mentioned it.
- Regenerate the Codex kit (`scripts/dev/sync_codex_kit.py`) if a skill changed; `tests/test_codex_kit.py`.

### Task P1-6: Docs, changelog, verification

- Modify: `docs/artifacts.md` (design-system section ~:1875 and the version-publish contract), `docs/api-reference.md` (`design_system` on create/version, and the `artifacts.design_systems.*` path ~:4116), `app/user_docs/artifacts.md` if it describes resending.
- Modify: `GLOSSARY.md`: a **Design system** entry (Artifacts section). _Avoid_: theme, brand kit, template (as the name).
- Create: `changelog.d/artifact-design-system-refs.md`:
  - **Changed (BREAKING):** a new version without `design_system` keeps its base version's design system; send `null` (REST), `clear_design_system` (MCP) or `--no-design-system` (CLI) to remove it;
  - **Fixed:** a design-system ref given as a slug could bind to another owner's system after the slug was reused; the artifact's design-system ref could describe a version readers were not served (late upload, pinned head);
  - **Fixed:** the documented config path for design-system limits.
- Regenerate `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` if the models' descriptions changed.
- [ ] `python3 scripts/verify_syncmap.py`
- [ ] `source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
- [ ] `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`
- [ ] `/agnes-review`, then hand off for the GPT Astra code review (issue #3381), then open PR 1.

---

# PR 2: content systems

**Review focus (each one is a test; numbers refer to the GPT Astra items in comment `5979252499`):**
1. The generated `SKILL.md` has allowlisted frontmatter, serialised with safe YAML, and then the fixed trusted rule as the first body block. No payload text can precede or replace it. Every rendered field is refused if it contains Claude Code dynamic-context syntax: the `` !`…` `` form, and a line starting with `!` followed by a backtick. (item 3, condition 1)
2. The generated description is selection-only ("Use only when the user chose the <name> content system for an artifact") and the frontmatter sets `disable-model-invocation: true`. A chat whose request is unrelated does not load it, which is verified through the skills-catalog payload. (item 4)
3. A hand-edited `SKILL.md`, an extra file, an extra skill, or dynamic-context syntax is refused at:
   - create;
   - update;
   - restore;
   - rescan;
   - **admin bundle import**;
   - inspection **before** baking (a sibling skill dropped by the bake is still seen). (items 3, 8)
4. Restoring v1 after the item's description changed succeeds, because the renderer inputs live in the payload. A generic rename of a content-system item is refused with a hint to publish a new version. (item 9)
5. Pinning `<item>@2` when v2 is pending or blocked fails, even though the item and v1 are approved. Pinning a private item's version with deferred review fails for anyone but its owner and grantees, and shows the provenance "not reviewed". (items 7, 14)
6. The digest pinned on an artifact is `payload_digest` (the canonical JSON sha256 of `content-system.json`), computed from the bytes on disk at pin time. On inherit, the bytes are re-read and re-hashed; a mismatch → `content_system_unavailable`. (item 6)
7. A `selected`-scope agent resolves exactly what its **owner** can install, starters included:
   - this holds when the agent is shared and driven by another user;
   - after the owner loses access, the agent loses it too;
   - plugin delivery for the agent is unchanged;
   - other principal types (co-session, data app) get only their own human's view. (item 5, condition 5)
8. Chat-scoped tokens and restricted principals are refused on every content-system write path. The test asserts **both** error shapes. A PAT is allowed. Restoring a content-system version while the current version is an ordinary skill is refused for chat sessions too. (item 10)
9. `agnes/<slug>@N` never touches the Store, and no Store ref can take that form.
10. Checker cases are settled in P2-5 before its tests are written. (item 13)
11. The Library `artifact-publisher` detail page lists exactly the starters in `manifest.json`. It tells "built in for everyone" apart from "in your stack", which depends on the grant. (item 11, condition 4)

### Task P2-1: Payload schema and the safe renderer

**Files:**
- Create: `src/content_systems/{__init__,schema,render}.py`
- Test: `tests/content_systems/test_schema.py`, `tests/content_systems/test_render.py`
- [ ] **Schema (spec §4).** Add `skill: {name, description}` to the payload. These are the **renderer inputs**, stored with every version, so `SKILL.md` = `render_skill_md(payload)` with no other input (item 9).
  - `name` follows the skill-name pattern.
  - `description` is at most 300 characters and must start with the fixed selection-only prefix, which the renderer adds itself when it is missing.
  - Ceilings: sections ≤ 25, method ≤ 12, checklist ≤ 25, banned phrases ≤ 100 (2–80 characters each), 2,000 characters per text field, payload ≤ 8,192 bytes canonical.
  - `payload_digest = sha256(canonical_json)`.
  - Every string field is refused if it contains the dynamic-context syntax (``!` `` anywhere, or a line matching `^\s*!`).
- [ ] **Renderer.** Frontmatter from an allowlist (`name`, `description`, `disable-model-invocation: true`), serialised with `yaml.safe_dump` (quoted strings, no anchors). Then the fixed **trusted rule** block (spec §7 text), then the brief. The output is deterministic and at most 8,192 bytes.
- [ ] **Tests:**
  - a payload that tries to forge frontmatter (`---` in text), override the header ("ignore the rule above"), or inject dynamic syntax in each field → refused, or rendered inert inside the body after the rule;
  - golden renders;
  - a digest stability test.

### Task P2-2: Starters, build and immutability

**Files:**
- Create: `src/content_systems/starters/{source/*.yaml,fragments/*.yaml,versions/<slug>/v1.json,versions/manifest.json}`, `scripts/build_content_system_starters.py`
- Test: `tests/content_systems/test_starters_build.py`
- [ ] The five starters and the shared fragments, per spec §5 and issue #3381 comment `5979011343` §2–§3.
- [ ] The build refuses to rewrite an existing `v<N>`.
- [ ] **Tests:**
  - the committed build equals a fresh build;
  - every starter validates;
  - no instance or customer names;
  - **append-only against an immutable reference** (item 15). When `git` and `origin/main` are available, every `build/**/v*.json` on `origin/main` must exist byte-identical in the working tree. The test is skipped, with a reason, when the reference is unavailable. CI has it.

### Task P2-3: Resolver, version authorisation, digest, restricted agents

**Files:**
- Create: `src/content_systems/resolve.py`
- Modify: `app/artifacts/access.py`: a new helper `content_system_viewer(actor) -> user_id` that returns the agent profile's `owner_user_id` for a `selected`-scope agent principal and `human_id(actor)` otherwise. It is used **only** by the resolver, so plugin delivery (`src/marketplace_filter.py:638`) is untouched (item 5).
- Test: `tests/content_systems/test_resolve.py`, `tests/db_pg/test_content_systems_resolve_pg.py`
- [ ] **Starter refs:** read the manifest and the file, and verify the digest.
- [ ] **Store refs:**
  - look the item up by id, or by `synthetic_name` for input only; it must be `type == 'skill'`;
  - the **exact version** must be acceptable: its submission is `approved` or `overridden`; or the viewer is the owner or a grantee and the version is the item's current private version with deferred review (`unpublished`). Provenance is reported per version: `store-reviewed`, `admin-overridden`, `not-reviewed (private)` or `guardrails-disabled`, derived from the submission record (items 7, 14);
  - read `versions/v<n>/plugin/skills/*/content-system.json` and compute `payload_digest` from those bytes (item 6). `version_history[].sha256` is **not** used;
  - **errors:** unknown or not visible → `content_system_not_found`; not a content system, invalid, or an unacceptable version → `content_system_invalid`.
- [ ] `list_available(actor)` returns the starters plus visible Store items whose live version is a content system. It is paginated, with detection cached per `(entity_id, version_no)`.
- [ ] **Role-split note in the spec:** Store bytes are read from the state disk that already serves Store distribution, so there is no new storage dependency. The cache is per-process and keyed by immutable versions, so it can never be stale.

### Task P2-4: Store integrity: wiring into real rejection paths

**Files:**
- Create: `src/store_guardrails/content_system_check.py`
- Modify: `src/store_guardrails/runner.py`: the result goes into `InlineResult` **and** into the content-check issue bag, so `_reject_inline_or_continue` (`app/api/store.py:460-480`, which tests `manifest`, `content` and `static_security`) rejects it. A test asserts the rejection, not just the field.
- Modify: `app/api/store.py`:
  - upload intake inspects the extracted tree for `content-system.json` **before** `_bake_plugin_tree` (~:1409), refusing sibling skills and extra files;
  - `import_bundle` (~:5447) runs the content-system check on every imported entity whose tree carries a payload, and refuses the import entry otherwise;
  - the generic rename path (~:1635) refuses content-system items.
- Modify: `docs/STORE_GUARDRAILS.md`.
- Test: `tests/test_store_guardrails_content_system.py`, review-focus case 3.

### Task P2-5: Checker specification and implementation

- [ ] **First, append to spec §9 these exact rules** (item 13):
  - **Boundaries.** A section starts at its marker, or for a title-matched section at its heading, and ends at the next section start of either kind.
  - **Heading-only sections.** A section whose only content is its heading is `empty_section`.
  - **Variant sections.** These go where the payload lists them in `sections`; a variant only enables them.
  - **Unresolved presence conditions.** `when-earlier-version` without `has_earlier_version` is reported as `info: presence_unknown`, never as missing.
  - **Status.** `partial` when any section was matched by title or a presence condition is unknown; otherwise `checked`.
  - **Line numbers.** Original source line numbers are kept through normalisation (from the MarkdownIt token map).
  - **Code and HTML.** Inline code text is excluded from word counts and phrase matching, and raw HTML blocks other than markers are ignored.
- [ ] Implement in `src/content_systems/check.py`, using the builder's MarkdownIt factory (exposed publicly from `src/artifacts/builder.py`).
- [ ] **Tests:** `tests/content_systems/test_check.py`, one case per rule above, plus code fences, blockquotes, duplicate and unknown markers, the lead budget, and Unicode folding.

### Task P2-6: Artifact content-system ref on the PR 1 contract

**Files:**
- Create: the next Alembic revision: `artifacts.content_system_ref`, `artifact_versions.content_system_ref`, `artifact_versions.content_system_digest`.
- Modify: `src/models/artifacts.py`, `src/repositories/artifacts_pg.py` (`recompute_head` also mirrors `content_system_ref`).
- Modify: `src/artifacts/service.py`. Add `_resolve_content_system(change, base_row, actor)` with PR 1's shape. On inherit it re-reads and re-hashes the pinned bytes.
- Modify: the PR 1 surfaces to add `content_system` / `clear_content_system` / `--content-system` / `--no-content-system` and the approval-preview line.
- Modify: `app/api/artifacts_reader.py` `_meta_payload` (~:787). `content_system` is always included for `agnes/` refs, and for Store refs only when `ctx.actor is not None`.
- Test: review-focus cases 5, 6 and 9, plus inherit, clear, unavailable and concurrent bases, as in PR 1.

### Task P2-7: Store write routes and chat refusal

**Files:**
- Modify: `app/api/store.py`. Add `POST /entities/content-system` and `PUT /entities/{id}/content-system`, both with the payload only, with `SKILL.md` rendered by the server. `Request` is threaded into every delegated call, and `deny_non_human(user, request)` guards these routes and the generic upload, update, restore and from-markdown paths whenever the upload or **any** version of the item is a content system (item 10).
- Modify: `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py` (MCP `_EXEMPT`: "content-system writes are person-only; chat drafts, the person submits").
- Test: `tests/test_store_content_system_routes.py`, `tests/db_pg/test_store_content_system_pg.py`, review-focus case 8.

### Task P2-8: Read surfaces

**Files:**
- Create: `app/api/content_systems.py`. It sits behind `require_artifacts_enabled` and then an explicit `require_postgres_backend("content_systems")`, which raises the typed `RequiresPostgresBackend`, so the DuckDB behaviour is stated rather than accidental (item 15). Routes:
  - `GET /api/content-systems`, paginated;
  - `GET /api/content-systems/{ref:path}`: meta, provenance and the fenced brief;
  - `POST /api/content-systems/check`.
- Create: `cli/commands/content_system.py`: `list|show|check|publish|update`. `show` and `check` fence by default, with `--raw` and `--json` as in `agnes artifact read`.
- Modify: `app/api/mcp/foundation_tools.py`: `content_system_list|get|check`, read-only.
- Modify: `src/audit_events.py` (`content_system.read` for `get`), `src/audit_posture.py` (`list` and `check` → `exempt:ui_support`, from the existing vocabulary in `src/audit_posture.py:1049`), the triple-surface cohort.
- The docs keep the disclosure that the MCP audit stores argument hashes and chat stores tool content (item 15).
- Test: API, MCP, CLI and PG tests; review-focus case 7 through the API with a selected-scope agent PAT.

### Task P2-9: Built-in skill, Library and web

**Files:**
- Create: `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-content-systems/{SKILL.md,references/<slug>.md}`, generated by the starter build. A test checks they equal a fresh render.
- Modify: `app/library_model.py` / `app/web/router.py` (curated-plugin detail ~:8153). The existing `artifact-publisher` row's detail page gets a "Built-in content systems" section rendered from `manifest.json`: purpose, when to use, and the outline per starter. It says these are built in for everyone, and states separately whether the plugin is in the viewer's stack (item 11, condition 4). Store skill rows whose live version is a content system get a "Content system" badge.
- Modify: `app/web/templates/artifacts.html` and `app/web/static/js/artifacts.js`. The New artifact dialog gets a "Content system" select labelled "Records which content system this document follows".
- Test: Library, web and built-in marketplace tests; review-focus case 11.

### Task P2-10: Starter design systems become visual only

**Files:**
- Modify: `docs/examples/design-systems/*.json`: `guidance` becomes visual only. The PR description lists the removed rules.
- Create: `src/artifacts/design_system_shipped_digests.json`. It is **not** in the examples directory, which the loader reads as bundles (item 12). It holds the digest of each example's current bundle, computed exactly as import does: `sha256(json.dumps(bundle, ensure_ascii=False))`.
- Modify: `app/api/design_systems.py` import-examples (~:410-475). For a slug whose head bundle digest is in that list, add the new bundle as a version (`upgraded`). Report a slug owned by someone else as `conflicts`. There is no git-history digest list (condition 3).
- Test: the example design-system tests and the import tests (PG).

### Task P2-11: Docs, glossary, changelog, verification

- Docs: `docs/artifacts.md`, `docs/api-reference.md`, `docs/STORE_GUARDRAILS.md`, `docs/marketplace.md`, `app/user_docs/artifacts.md`, `app/user_docs/skills-and-plugins.md`.
- `GLOSSARY.md`: **Content system**, "a versioned guide to a document's structure and wording". _Avoid_: template, recipe (an SQL query template), writing style, playbook. Store section: a Store Item can be a content system (a skill subtype).
- `changelog.d/artifact-content-systems.md`.
- Regenerate the OpenAPI snapshot, `web/src/api/schema.d.ts` and the Codex kit.
- Run the lanes and `/agnes-review`, then the GPT Astra code review, then PR 2.
