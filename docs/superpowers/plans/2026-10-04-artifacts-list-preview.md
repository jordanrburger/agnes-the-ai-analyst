# Artifacts List Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship an opt-in alternative artifacts list page (`/artifacts-preview`) next to the unchanged `/artifacts`, invite every user to it through a slim banner, and collect visits plus a thumbs vote with an optional comment so the team can decide whether it replaces the current page.

**Architecture:** Backend adds read-only facets and list filters over existing `artifacts` / `artifact_versions.keywords` data (no new tag storage: topics are the head version's keywords normalized at read time; "My labels" are the existing private tags), a server-derived access label per row, and one Postgres-only table for preview visits and feedback. Frontend is a new React SPA route; the Jinja `/artifacts` page only gains a dismissible banner. One live switch gates the banner, the route and the feedback API.

**Tech Stack:** FastAPI, SQLAlchemy Core on Postgres, Alembic, Jinja2, React + TanStack Router (`web/`), vitest, pytest.

**Spec:** Published design "Artefakty ve velkém: návrh UX" — https://artifacts.agnes.keboola.dev/p/SYd33ePGNuxp_eqcnEiezqLf (mockups A–F). Product decisions (2026-10-04, Petr): topics 1–2 per row; default view All with a Final section on top; banner shown to everyone when the switch is on; feedback = thumbs up/down + optional comment; build independently of the unmerged `claude/final-artifacts-lifecycle` branch. Reviewed by GPT-6 Astra (2026-10-04); its findings are folded in.

## Global Constraints

- PG-only (A3): new table = Alembic revision `0188_ui_preview_feedback` (parent `0187_artifact_form_responses`; recheck the head at integration) + `src/repositories/ui_preview_feedback_pg.py`, registered PG-only in `src/repositories/__init__.py` `_REGISTRY` with a `ui_preview_feedback_repo()` factory; no `src/db.py` step. On the DuckDB backend every new route answers the typed `501 requires_postgres_backend`.
- Switch `artifacts_list_preview`: `config_keys=("features", "artifacts_list_preview")`, `env_var=""`, `kind="bool"`, `default=False`, `effect="live"`, `category="product"`, `editable=True`, `description="Offers every user the new artifacts list at /artifacts-preview: a banner on /artifacts invites them and the preview collects visits and a thumbs vote with an optional, admin-visible comment. Off hides the banner, the page and the feedback API. Requires artifacts and the Postgres app-state backend."`. Read on every request, never cached.
- `preview_enabled(key) -> bool` lives in `app/api/ui_previews.py`; true only when the key is known, the switch is on, artifacts are enabled AND the app-state backend is Postgres.
- Preview key is a closed set: `{"artifacts-list"}`. Unknown key → `404 unknown_preview`; known but disabled → `404 preview_disabled` (unknown wins).
- Banner dismissal key: `agnes.preview_banner.artifacts-list.v1` (bump `v1` when the preview materially changes).
- Comment max 2000 chars; vote ∈ {-1, 1} or null (visit only). One row per (preview_key, user_id).
- Topics: lowercase, trim, collapse whitespace; drop `TOPIC_STOPLIST = {"draft", "final", "artifact", "artifacts", "agnes", "document", "within"}`. No plural merging, no ubiquity heuristics (deferred). Topic filter and topic counts use the same exact normalized value, counted per distinct artifact.
- One complete filter builder serves `list_view` and `list_view_facets`: visibility, `view`, restricted-principal narrowing, `q`, `owner`, `tag`, `keyword`, `status`, `has_live_data`, `watching`, `agent`, `made_by_agents`, `include_trashed`. Facets ignore exactly: the status facet ignores `status`; every other facet honours all filters.
- `view=instance` stays admin-only on facets (`403 admin_required`, same as the list).
- Restricted principals (agent / co-session PAT): `tag`, `watching` and `made_by_agents` → `400 person_only_filter`; facets omit `my_labels`; every ui-preview route → `403 person_required` (rule as `app/artifacts/access.py:80`).
- "Made by my agents" = `owner_user_id = caller AND created_by_agent_id IS NOT NULL`.
- Access label (server-derived on each list row, field `access_label`): `public` when `visibility='public'`; `everyone` when `visibility='instance' AND instance_audience='everyone'`; `only_owner` when no group grant, no artifact grant, no user grant; else `selected`.
- CSRF: cookie-authenticated PUTs rely on the existing origin middleware (`app/middleware/csrf_origin.py`); tests prove same-origin success and cross-origin rejection.
- Audit posture (`src/audit_posture.py`), declared explicitly: `GET /api/artifacts/facets` → `artifact.read` (as the list); `GET /api/ui-previews/{key}` → exempt, own state; `PUT /api/ui-previews/{key}/feedback` → `ui_preview.feedback_submitted` via `log_safe` with `{preview_key, vote}` only (never the comment); `GET /api/admin/ui-previews/{key}/feedback` → `ui_preview.feedback_read`; `GET /artifacts-preview` (SPA shell) → as other SPA pages. Both new actions registered in `src/audit_events.py`.
- Surface coverage: `artifact_list` MCP tool gains `agent` and `made_by_agents` (it mirrors list filters); facets get an MCP tool `artifact_facets` and CLI `agnes artifact facets`; ui-preview routes are classified REST/web-only with reason "person-only UI experiment feedback" in the triple-surface classification (`tests/test_documentation_api_triple_surface.py`), admin summary gets CLI `agnes admin ui-preview feedback <key> [--json]`. API reference rows for every new route.
- Docs: `app/user_docs/artifacts.md` keeps its `artifacts` gate; new page `app/user_docs/artifacts-preview.md` with a new registered gate `artifacts_list_preview` (`FEATURE_GATES`/`GATED_PATHS` in `app/documentation.py`).
- No customer names in shipped files. User-visible copy in English. Design-system components and `--ds-*` tokens only; a `bespoke.json` entry exempts the layout archetype, not the component rules.
- CHANGELOG fragment `changelog.d/artifacts-list-preview.md` (`### Added`).

## Review Focus

1. Facet counts leaking invisible artifacts or private labels — every count must equal what paging through `list_view` with the same filters returns.
2. An agent PAT on facets, list person-only filters, or ui-preview routes — typed 4xx, never 500, never another person's state.
3. Empty instance / zero matches — facets return zeros and empty arrays; page shows mockup F empty states.
4. Switch flipped off mid-session — page load redirects (shell guard), feedback PUT answers `404 preview_disabled`.
5. Keywords NULL, empty, or only stoplisted — no topic chips, skipped in facets.

## Acceptance (product)

Review on **2026-10-25** using `agnes admin ui-preview feedback artifacts-list`: replace `/artifacts` if ≥ 10 distinct visitors, ≥ 30 % of them returned on another day, thumbs-up > 2× thumbs-down, and no comment names a blocker that the current page handles. Otherwise iterate or drop.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/artifacts/topics.py` (new) | Keyword → topic normalization |
| `src/repositories/artifacts_pg.py` | Complete shared filter builder; `list_view` new filters + `access_label` + `created_by_agent_name`; `list_view_facets` |
| `app/api/artifacts.py`, `app/api/artifacts_models.py` | List params, facets route + models, `head_topics` |
| `app/api/mcp/foundation_tools.py`, `cli/commands/artifact.py` | `artifact_list` params, `artifact_facets`, `agnes artifact facets` |
| `migrations/versions/0188_ui_preview_feedback.py`, `src/db_pg.py` | Visits + feedback table |
| `src/repositories/ui_preview_feedback_pg.py` (new) | Record visit, upsert vote, get mine, admin summary |
| `app/api/ui_previews.py` (new) | `preview_enabled`, routes, response models |
| `app/switches.py`, `docs/feature-flags.md` | Switch |
| `cli/commands/admin_ui_preview.py` (new) | Admin summary CLI |
| `app/web/router.py`, `app/web/templates/artifacts.html`, `app/web/static/js/artifacts_list.js`, `app/web/static/js/artifacts.js` | Banner; `?new=1` opens the existing New artifact dialog |
| `web/spa-routes.json`, `app/web/spa.py`, `web/src/routes/artifacts-preview.tsx`, `web/src/features/artifacts-preview/*`, `web/src/patterns/bespoke.json` | New page |
| `app/user_docs/artifacts-preview.md`, `app/documentation.py` | User doc |

## Dependencies and ownership

- Task 1 → Task 2. Task 3 independent. Task 4 needs Task 3 (`preview_enabled`). Task 5 needs Tasks 2 and 3.
- Shared generated files (`tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`, `web/src/routeTree.gen.ts`, `web/gates/pages.json`, `docs/api-reference.md`, `src/audit_posture.py`, `src/audit_events.py`) are regenerated/merged once by the integrator after all tasks; tasks may touch them locally to make their own tests pass, the integrator resolves.

---

### Task 1: Topic normalization (pure)

**Files:** Create `src/artifacts/topics.py`; Test `tests/artifacts/test_topics.py`

**Interfaces:** Produces `normalize_topic(raw: str) -> str | None`; `row_topics(keywords: list[str] | None, limit: int = 2) -> list[str]` (normalized, de-duplicated, author order, stoplist dropped).

- [ ] **Step 1: Failing tests**

```python
def test_normalize_topic_stoplist_and_case():
    assert normalize_topic("  Pricing   Model ") == "pricing model"
    assert normalize_topic("Draft") is None
    assert normalize_topic("") is None

def test_row_topics_takes_first_two_valid():
    assert row_topics(["draft", "Security", "security", "sandbox", "csp"]) == ["security", "sandbox"]
    assert row_topics(None) == []
    assert row_topics(["draft", "final"]) == []
```

- [ ] **Step 2:** `pytest tests/artifacts/test_topics.py -q` → FAIL.
- [ ] **Step 3:** Implement with `TOPIC_STOPLIST` from Global Constraints.
- [ ] **Step 4:** → PASS.
- [ ] **Step 5:** Commit `feat(artifacts): normalize head keywords into topics`.

### Task 2: Complete list filters, access label and facets

**Files:** Modify `src/repositories/artifacts_pg.py`, `app/api/artifacts.py`, `app/api/artifacts_models.py`, `app/api/mcp/foundation_tools.py`, `cli/commands/artifact.py`, `docs/api-reference.md`, `src/audit_posture.py`. Tests: `tests/db_pg/test_artifacts_list_facets_pg.py`, `tests/test_artifacts_api.py`, CLI/MCP tests beside existing artifact ones, smoke inventory entry for `GET /api/artifacts/facets` on both backends.

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `ArtifactsPgRepository._list_view_where(...)` extended (or a new `_list_filters`) so it alone builds every filter in Global Constraints; `list_view` and `list_view_facets` both call it. `list_view(..., agent: str | None = None, made_by_agents: bool = False)`; rows add `created_by_agent_name` (LEFT JOIN `agents`) and `access_label`.
  - `list_view_facets(user_id, *, group_ids, view, is_admin, q, owner, tag, keyword, status, has_live_data, watching, agent, made_by_agents, include_trashed, principal_ids, principal_agent_id) -> dict` → `{"status": {"draft","final","trashed"}, "topics": [{"topic","count"}] (top 20, distinct artifacts), "owners": [{"user_id","name","count"}], "agents": [{"agent_id","name","count"}], "made_by_my_agents": int, "my_labels": [{"tag","count"}] | None, "total": int}`. `my_labels` counts the caller's tags over the filtered visible ids only; `None` for a restricted principal. Topic counts: normalize in Python over `(artifact_id, keyword)` pairs from the filtered set, count distinct ids.
  - `GET /api/artifacts/facets` (register before `/{artifact_id}`), `response_model=ArtifactFacetsResponse`. `GET /api/artifacts` adds `agent`, `made_by_agents`, `watching`; `keyword` filter matches the normalized topic. Rows add `head_topics = row_topics(head_keywords)`, `access_label`, `created_by_agent_name`.

- [ ] **Step 1: Failing tests**
  - `test_facet_counts_match_paged_list` — for a fixture of mixed owners/status/keywords and several filter combos, every facet count equals the count from `list_view` with that value as a filter.
  - `test_facets_status_ignores_status_filter`.
  - `test_facets_exclude_invisible_artifacts_and_their_labels` (another user's private artifact tagged by the caller before access was revoked does not appear in `my_labels`).
  - `test_topic_counts_are_per_distinct_artifact` (`["Security", "security"]` on one artifact → count 1).
  - `test_made_by_my_agents_requires_ownership`.
  - `test_access_label_mapping` (four cases).
  - API: `test_facets_instance_view_admin_only` (403), `test_restricted_principal_person_only_filters_400` (tag/watching/made_by_agents), `test_restricted_principal_facets_no_labels`, `test_facets_empty_instance`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement repository, routes, models, MCP (`artifact_list` params + `artifact_facets`), CLI, audit posture, API reference.
- [ ] **Step 4:** Run new tests + `tests/test_artifacts_api.py tests/test_mcp_tool_parity.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py` → PASS.
- [ ] **Step 5:** Commit `feat(artifacts): list facets, agent filters and access labels`.

### Task 3: Switch, visits and feedback

**Files:** Create `migrations/versions/0188_ui_preview_feedback.py`, `src/repositories/ui_preview_feedback_pg.py`, `app/api/ui_previews.py`, `cli/commands/admin_ui_preview.py`. Modify `src/db_pg.py`, `src/repositories/__init__.py`, `app/main.py`, `app/switches.py`, `src/audit_events.py`, `src/audit_posture.py`, `docs/feature-flags.md`, `docs/api-reference.md`, `cli/main.py`, `tests/db_pg/_parity_sweep_util.py`. Tests: `tests/db_pg/test_ui_preview_feedback_pg.py`, `tests/test_ui_previews_api.py`, CLI test, smoke inventory (both backends).

**Interfaces:**
- Table `ui_preview_feedback(preview_key text, user_id text, first_seen_at timestamptz, last_seen_at timestamptz, visit_days int default 1, vote smallint NULL CHECK (vote IN (-1,1)), comment text NULL, voted_at timestamptz NULL, PRIMARY KEY (preview_key, user_id))`.
- Repo: `record_visit(key, user_id) -> dict` (insert or bump `last_seen_at`; `visit_days += 1` only when the UTC date changed), `set_feedback(key, user_id, vote, comment) -> dict`, `get(key, user_id) -> dict | None`, `summary(key, *, limit: int = 200) -> {"visitors","returning","up","down","comments": [{"user_id","name","vote","comment","voted_at"}]}` (non-empty comments, newest first, capped by `limit`).
- `GET /api/ui-previews/{key}` → records the visit, returns `{key, enabled, my_feedback: {vote, comment} | null}`.
- `PUT /api/ui-previews/{key}/feedback` `{vote: -1|1, comment?: str ≤ 2000}` → stored row.
- `GET /api/admin/ui-previews/{key}/feedback?limit=` (`require_admin`) → summary.
- All person-only (`403 person_required`); all `response_model`s typed.

- [ ] **Step 1: Failing tests:** `test_visit_counts_new_day_once`, `test_feedback_upsert_replaces_vote`, `test_vote_must_be_plus_or_minus_one` (422), `test_comment_over_2000_rejected` (422), `test_unknown_key_404_wins_over_disabled`, `test_disabled_switch_404`, `test_restricted_principal_403_person_required`, `test_admin_summary_counts_and_limit`, `test_non_admin_summary_403`, `test_cross_origin_cookie_put_rejected`, `test_duckdb_backend_typed_501`, `test_audit_record_has_no_comment`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implement (switch fields verbatim from Global Constraints).
- [ ] **Step 4:** New tests + `tests/test_repository_registry.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py` → PASS.
- [ ] **Step 5:** Commit `feat(ui-previews): preview switch, visits and thumbs feedback`.

### Task 4: Banner on the current page

**Files:** Modify `app/web/router.py` (`artifacts_list_page` passes `preview_enabled("artifacts-list")`), `app/web/templates/artifacts.html`, `app/web/static/js/artifacts_list.js`, `app/web/static/js/artifacts.js` (`?new=1` opens the New artifact dialog on load). Test: existing artifacts web page test module.

Copy (exact): "**Try the new Artifacts page.** Topics, people and agents in one sidebar, final documents on top." Buttons: "Open the new page" (link `/artifacts-preview` carrying the current `q`, `status` and `view`) · "Not now" (sets the dismissal key from Global Constraints; storage wrapped in try/catch).

- [ ] **Step 1:** Failing tests `test_banner_shown_when_switch_on`, `test_banner_absent_when_switch_off`, `test_banner_link_preserves_filters`.
- [ ] **Step 2:** → FAIL. **Step 3:** Implement; nothing else on the page changes. **Step 4:** + `tests/test_design_system_contract.py` → PASS. **Step 5:** Commit `feat(artifacts): invite users to the new list preview`.

### Task 5: The new page (`/artifacts-preview`)

**Files:** Modify `web/spa-routes.json` (`{"path": "/artifacts-preview", "spa": true, "title": "Artifacts (new)", "chrome": "app", "guard": "artifacts_list_preview", "admin": false, "legacy": false}`), `app/web/spa.py` (`GUARDS["artifacts_list_preview"] = lambda: preview_enabled("artifacts-list")`; guard redirect stays `/`), `web/src/patterns/bespoke.json`, `app/user_docs/artifacts-preview.md`, `app/documentation.py`. Create `web/src/routes/artifacts-preview.tsx`, `web/src/features/artifacts-preview/{ArtifactsPreviewPage,Sidebar,ArtifactRow,SearchTokens,Inspector,FeedbackButton}.tsx` + tests, `api.ts`. Regenerate route tree and `web/gates/pages.json`; extend `tests/test_spa_shell.py`.

**Interfaces:** Consumes Task 2 list/facets fields, Task 3 ui-preview routes, existing `GET /api/artifacts/{id}`, `PUT /api/artifacts/{id}/tags`.

URL state: `view=all|mine|shared|watching|agents|trash` (`agents` → `view=mine&made_by_agents=true`, `trash` → `status=trashed`), `status=all|final|draft`, `q`, `topic` (→ `keyword`), `owner`, `agent`, `label` (→ `tag`), `sel`.

Behaviour:
- Sidebar: Library (All I can see, My work, Shared with me, Watching, Made by my agents — hidden at 0), Topics (top 8 + "Browse all topics"), My labels (only when non-empty), Trash. Counts from facets for the current collection.
- Header: collection title + total, search, "New artifact" → `/artifacts?new=1`.
- Segmented All · Final · Drafts with counts; default All. In All: a Final section from its own request (`status=final&limit=5`, "Show all N final" when more), then Drafts from a separate paged request (`status=draft`, offset paging, "Load more"). No per-row status chip.
- Row: title (2-line clamp), 1-line summary, up to 2 `#topic` chips (click → `topic`), flags only when true (live data, `open_comments > 0`, `created_by_agent_name`, `access_label=public` in warning tone). Columns Name · Owner · Access · Edited. Access copy: `only_owner` "Only me" (or "Only owner" when not mine), `selected` "Selected people", `everyone` "Everyone", `public` "Public link".
- Row hover/focus actions: Watch, Copy link, Open.
- Search: grouped suggestions (Topics, People, Agents from facets; max 8); picking one adds a removable token; free text → `q`; show "Searching in <collection> · N results" and the row's `search_snippet`.
- Inspector (`sel`): uses the loaded row or fetches `GET /api/artifacts/{id}`; summary, owner, made by, access, version, opens, open comments, all topics, my labels (add/remove), Open. Esc closes.
- Empty states per mockup F.
- Feedback: compact "Feedback" button in the header opening a popover (👍 / 👎, optional comment ≤ 2000, Send), prefilled from `my_feedback`; a one-line note "You are trying the new Artifacts page · Back to the current page" (link carries current filters). The page calls `GET /api/ui-previews/artifacts-list` once on load (records the visit).
- No group-by in this version.

- [ ] **Step 1: Failing vitest tests:** `final section loads separately and renders before drafts`, `row shows at most two topic chips`, `access label copy` (table-driven), `topic suggestion adds a token and sets keyword`, `made by my agents hidden at zero`, `inspector fetches artifact outside loaded page`, `feedback popover sends vote and comment`, `empty final shows view drafts`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implement with DS components (`SidePanel`, `FacetFilter`, `RowActions`, `StateView`, DS `Modal`/popover).
- [ ] **Step 4:** `pnpm --dir web check`, vitest, frontend selftest + a11y gates per `docs/frontend-spa.md`, `.venv/bin/pytest tests/test_spa_shell.py tests/test_document_links.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(web): artifacts list preview page`.

### Task 6: Integrate, verify, ship

- [ ] Integrator regenerates shared generated files (see Dependencies), re-checks the migration head.
- [ ] Add `changelog.d/artifacts-list-preview.md`.
- [ ] `python3 scripts/verify_syncmap.py`, `--lane impacted`, `--lane fast`.
- [ ] Local run (`agnes-dev`): switch on → banner, preview renders with seeded data, vote round-trips, admin CLI summary shows visit + vote; screenshots for the PR.
- [ ] `/agnes-review`; PR ready (not draft); arm autofix + auto-merge.
