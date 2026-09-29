# Web page archetype inventory

**Status:** reference · **Date:** 2026-09-25 · **Feeds:** ADR-FE-6 in
[`2026-09-23-web-frontend-contracts-and-react-design.md`](2026-09-23-web-frontend-contracts-and-react-design.md)

Every server-rendered page template, sorted by the kind of page it is. The
question this answers is narrow: if the React rewrite gives each kind of page
one shared component, how many pages does each component serve, and how much
hand-built structure does it replace?

## 1. Method

- **Routes → templates.** Every `GET` handler under `app/web/` was parsed
  (AST, decorator path + the template names in the handler body): 137 GET
  handlers, 102 of which render a template directly; the rest redirect, stream
  a file, or render through a helper (`_render_library`, `_connect_page`,
  `_tokens_page`). The helpers were followed by hand. Templates rendered from
  auth providers, the CLI auth flow, data apps and the error handler were added
  from a repo-wide grep, as was `/admin/chat`, which `app/api/admin_chat.py`
  content-negotiates (HTML to a browser, JSON to its own table script).
- **Classification.** Each template was sorted by what the page *is* for the
  user, checked against structural signals (tables, forms and inputs, tabs,
  cards, `fetch(` calls, base template). Where signals disagreed, the purpose
  won: `/admin/sync` has tables but is a status dashboard; `/admin/tokens` has
  no `<table>` but is a list of tokens.
- **Excluded.** Base templates and partials (`base*.html`, `_*.html`), the SPA
  shells, HTML fragments served to `fetch` (`library_facts_section.html`,
  `library_matching_file_rows.html`) and `/_debug/*`.
- **Limit.** One reviewer's reading of 105 templates. The counts per archetype
  are robust to a handful of reassignments; the per-page labels are a starting
  point for each slice plan, not a verdict.

## 2. Result

| Archetype | What the user does there | Templates | Template lines |
|---|---|---:|---:|
| **Index** | Browse, search and filter a collection; open one; create one | 32 | 45 899 |
| **Detail** | Look at one entity; act on it; see its related records | 19 | 13 787 |
| **Form** | Create or edit one entity (incl. multi-step builders) | 7 | 3 579 |
| **Settings** | Change grouped configuration that is not an entity | 7 | 5 590 |
| **Dashboard** | Read status, KPIs and health at a glance; jump elsewhere | 10 | 6 821 |
| **Content** | Read a guide, changelog or legal text | 12 | 5 791 |
| **Flow** | Sign in, confirm, bind an account, wait on an interstitial | 15 | 1 744 |
| **Bespoke** | A workspace with its own interaction model | 3 | 2 051 |
| **Total** | | **105** | **85 262** |

Three archetypes (index, detail, form + settings) cover **65 of 105 templates
and 81 % of all template lines**. Index alone is more than half the lines.

## 3. How much is rebuilt page by page

Measured over the templates of each archetype:

| Archetype | Base templates in use | Distinct empty-state classes | Distinct search classes | Inline `<style>` lines | Hand-built `<table>` | `ds.table()` macro |
|---|---|---:|---:|---:|---:|---:|
| Index (32) | 5 — `base_admin_page` 12, `base_admin` 7, `base_index` 6, `base_page` 6, `base_ds` 1 | 31 | 12 | 10 239 | 20 | 0 |
| Detail (19) | 5 — incl. 3 still on the retired `base.html` | 10 | 9 | 2 863 | 10 | 0 |
| Dashboard (10) | 3 | 8 | 4 | 1 419 | 8 | 0 |
| Form (7) | 3 | 2 | 0 | 685 | 0 | 0 |
| Settings (7) | 4 | 2 | 3 | 796 | 1 | 0 |

The pattern the question suspected is real and measurable: 32 index pages
reach for five different page shells, name their empty state 31 different
ways, and carry ten thousand lines of page-local CSS. A shared table macro
exists in `_components.html` and no page uses it. `base_index.html` (#896) is
the Jinja side's own attempt at an index shell — six pages adopted it.

The consequence for the rewrite: a page-by-page port at pixel parity would
reproduce 31 empty states in React. A shared `IndexPage` replaces them with one.

## 4. What each archetype has to own

These are the parts every page of the kind rebuilds today, so they are what the
shared component must provide — nothing more:

- **Index** — page header (title, description, primary action), toolbar
  (search, filters, view toggle), body as table *or* card grid, row → detail
  link, row actions, bulk selection where it exists, pagination or "load more",
  and the four states: loading, empty (with and without active filters),
  error, and no access.
- **Detail** — header with the entity's identity, status and actions (incl. the
  destructive one behind a confirm), sections or tabs, related-record tables
  (these are small index bodies without the page header), and the same four
  states plus "not found".
- **Form** (and settings, which is a form without an entity) — sections with
  labelled fields, inline validation from the API's error payload, a sticky
  save / cancel bar, dirty-state leave warning, and multi-step for builders.
  Settings adds per-section save where a page has independent groups.
- **Dashboard** — a grid of KPI cards and panels, each with its own loading and
  error, and link-outs. Low count; it earns a component once two dashboards
  migrate, not before.
- **Content** — prose, code blocks, callouts. Candidates for staying
  server-rendered longest: no state, no API, nothing React improves.
- **Flow** — pre-auth or one-shot pages. They stay Jinja until the chrome
  moves (Phase 6); several render before a session exists.
- **Bespoke** — chat (own plan, Phase 5), the ontology builder, the studio
  workspace. They use the archetypes' parts (header, empty state, confirm) but
  not a whole archetype.

## 5. Per-page mapping

Sorted by template size within each archetype.

### 5.1 Index

| Template | Route | Lines | Note |
|---|---|---:|---|
| `admin_tables.html` | `/admin/tables` | 9417 | largest template in the tree; inline editing |
| `library.html` | `/library` | 5903 | also /marketplace, /data-packages, /memory, /stack — already one shared index for four routes |
| `skills.html` | `/skills` | 5209 |  |
| `admin_corporate_memory.html` | `/admin/corporate-memory` | 4658 | moderation queue, heavy inline JS |
| `admin_access.html` | `/admin/access` | 3177 | tabbed: groups, members, grants |
| `agents.html` | `/agents` | 3121 | card grid + builder panel |
| `admin_users.html` | `/admin/users` | 1881 |  |
| `admin_sessions.html` | `/admin/sessions` | 1844 |  |
| `semantic_layer_list.html` | `/semantic-layer` | 1365 |  |
| `admin_marketplaces.html` | `/admin/marketplaces` | 1259 |  |
| `admin_tokens.html` | `/admin/tokens` | 1175 |  |
| `activity_center.html` | `/admin/activity` | 910 | event log with filters |
| `artifacts.html` | `/artifacts` | 706 | tabs |
| `admin_data_packages.html` | `/admin/data-packages` | 652 |  |
| `corporate_memory.html` | `/corporate-memory` | 601 | tabs |
| `admin_semantic_sources.html` | `/admin/semantic-sources` | 586 |  |
| `admin_store_submissions.html` | `/admin/store/submissions` | 525 |  |
| `chats.html` | `/chats` | 510 |  |
| `admin_knowledge_digests.html` | `/admin/knowledge-digests` | 451 | the pilot |
| `admin_agents.html` | `/admin/agents` | 392 |  |
| `admin_mcp_sources.html` | `/admin/mcp-sources` | 385 |  |
| `admin/news_editor.html` | `/admin/news` | 336 | inline editor |
| `artifacts_design_systems.html` | `/artifacts/design-systems` | 163 | card grid |
| `admin_issues.html` | `/admin/issues` | 115 |  |
| `admin_store_lint.html` | `/admin/store/lint` | 111 | report list |
| `me_issues.html` | `/me/issues` | 95 |  |
| `admin_chat.html` | `/admin/chat` | 91 | served from `app/api/admin_chat.py` by content negotiation, so it is outside `web/gates/pages.json` (which scans `app/web`); its slice adds it |
| `data_apps.html` | `/apps` | 66 |  |
| `admin_studio_suggestions.html` | `/admin/studio/suggestions` | 62 |  |
| `me_artifact_watches.html` | `/me/artifact-watches` | 49 |  |
| `admin_linked_apps.html` | `/admin/linked-apps` | 48 |  |
| `admin_studio_index.html` | `/admin/studio` | 36 |  |

### 5.2 Detail

| Template | Route | Lines | Note |
|---|---|---:|---|
| `marketplace_item_detail.html` | `/marketplace/flea/{entity_id}` | 1865 |  |
| `marketplace_plugin_detail.html` | `/marketplace/flea/{entity_id}` | 1808 | same route, plugin kind |
| `admin_mcp_source_detail.html` | `/admin/mcp-sources/{source_id}` | 1488 |  |
| `admin_user_detail.html` | `/admin/users/{user_id}` | 1411 |  |
| `artifact_detail.html` | `/artifacts/{artifact_id}` | 1158 |  |
| `library_detail.html` | `/library/{slug}` | 834 |  |
| `admin_store_submission_detail.html` | `/admin/store/submissions/{submission_id}` | 790 |  |
| `admin_session_detail.html` | `/admin/sessions/{username}/{session_file}` | 625 | transcript viewer |
| `admin_package_detail.html` | `/admin/data-packages/{package_id}` | 543 |  |
| `semantic_layer_detail.html` | `/semantic-layer/{slug}` | 531 | tabs |
| `catalog_package_detail.html` | `/catalog/p/{slug}` | 511 | still extends legacy base.html |
| `data_app_detail.html` | `/apps/detail/{slug}` | 436 |  |
| `library_file_detail.html` | `/library/{slug}/f/{file_id}` | 428 |  |
| `semantic_layer_object.html` | `/semantic-layer/{slug}/{object_id}` | 352 |  |
| `memory_domain_detail.html` | `/memory/d/{slug}` | 304 |  |
| `catalog_table_detail.html` | `/catalog/t/{table_id}` | 278 | still extends legacy base.html |
| `admin_adoption_user.html` | `/admin/adoption/users/{user_id}` | 266 |  |
| `catalog_recipe_detail.html` | `/catalog/r/{slug}` | 130 | still extends legacy base.html |
| `library_facts_standalone.html` | `/library/{slug}/facts` | 29 | sub-view of library detail |

### 5.3 Form

| Template | Route | Lines | Note |
|---|---|---:|---|
| `store_upload.html` | `/store/new` | 1476 | multi-step |
| `semantic_model_builder.html` | `/semantic-layer/new` | 861 | builder |
| `store_edit.html` | `/marketplace/flea/{entity_id}/edit` | 491 |  |
| `admin_mcp_tool_grants.html` | `/admin/mcp-tools/{tool_id}/grants` | 343 | grant editor |
| `contribute_skill.html` | `/admin/contribute-skill` | 226 |  |
| `admin_package_builder.html` | `/admin/data-packages/new` | 126 |  |
| `admin_mcp_builder.html` | `/admin/mcp-sources/new` | 56 |  |

### 5.4 Settings

| Template | Route | Lines | Note |
|---|---|---:|---|
| `admin_server_config.html` | `/admin/server-config` | 2929 |  |
| `profile.html` | `/me/profile` | 829 |  |
| `admin_datasource_credentials.html` | `/admin/datasource-credentials` | 587 |  |
| `admin_prompts.html` | `/admin/prompts` | 526 | tabs |
| `admin_data_sources.html` | `/admin/data-sources` | 425 |  |
| `me_connections.html` | `/me/connections` | 247 |  |
| `me_memory_mining.html` | `/me/memory-mining` | 47 |  |

### 5.5 Dashboard

| Template | Route | Lines | Note |
|---|---|---:|---|
| `admin_session_analysis.html` | `/admin/session-analysis` | 1353 |  |
| `admin_semantic_layer.html` | `/admin/semantic-layer` | 1347 | health report |
| `me_activity.html` | `/me/activity` | 1168 |  |
| `admin_usage.html` | `/admin/telemetry` | 767 |  |
| `admin_hub.html` | `/admin` | 612 | hub of links |
| `admin_sync.html` | `/admin/sync` | 556 | status |
| `admin_extraction.html` | `/admin/extraction` | 347 | status |
| `admin_adoption.html` | `/admin/adoption` | 294 |  |
| `admin_database.html` | `/admin/database` | 193 | status |
| `admin_moderation_hub.html` | `/admin/store` | 184 | hub |

### 5.6 Content

| Template | Route | Lines | Note |
|---|---|---:|---|
| `how_it_works.html` | `/how-it-works` | 1919 |  |
| `install.html` | `/setup` | 1058 | install guide |
| `home_not_onboarded.html` | `/home` | 1050 | onboarding landing |
| `setup_advanced.html` | `/setup-advanced` | 609 |  |
| `store_examples.html` | `/store/examples` | 341 |  |
| `mcp_connect.html` | `/mcp-connect` | 289 | also /me/ai-connector |
| `marketplace_guide.html` | `/marketplace/guide/curated` | 272 |  |
| `whats_new.html` | `/whats-new` | 159 |  |
| `news.html` | `/news` | 35 |  |
| `privacy.html` | `/privacy` | 32 |  |
| `marketplace_format_guide.html` | `/marketplace/format-guide` | 14 |  |
| `documentation_api.html` | `/documentation/api` | 13 |  |

### 5.7 Flow

| Template | Route | Lines | Note |
|---|---|---:|---|
| `setup.html` | `/first-time-setup` | 381 | wizard |
| `error.html` | `(error handler)` | 242 |  |
| `login.html` | `/login` | 237 |  |
| `login_email.html` | `/login/password` | 147 |  |
| `password_change.html` | `(auth provider)` | 131 |  |
| `data_app_waking.html` | `(data apps)` | 103 | interstitial |
| `sso_test_result.html` | `(auth provider)` | 90 |  |
| `password_setup.html` | `(auth provider)` | 82 |  |
| `password_reset.html` | `(auth provider)` | 81 |  |
| `login_magic_link_sent.html` | `(auth provider)` | 69 |  |
| `login_magic_link.html` | `/login/email` | 62 |  |
| `password_reset_request.html` | `(auth provider)` | 42 |  |
| `slack_bind.html` | `/slack/bind` | 36 |  |
| `cli_auth_confirm.html` | `(CLI auth)` | 29 |  |
| `logout.html` | `/auth/logout` | 12 |  |

### 5.8 Bespoke

| Template | Route | Lines | Note |
|---|---|---:|---|
| `chat.html` | `/chat` | 1048 | streaming, own plan (Phase 5) |
| `ontology_builder.html` | `/admin/ontology` | 782 | graph builder |
| `admin_studio.html` | `/admin/studio/{domain}` | 221 | studio workspace |
