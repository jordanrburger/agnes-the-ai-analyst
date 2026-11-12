# My connections as a tool marketplace — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `/me/connections` into a searchable, filterable grid of tool cards with popularity, plain-language access and a side panel, backed by new fields on `GET /api/me/connections`.

**Architecture:** The backend enriches each per-user MCP source and each personal data-source credential with catalog copy (name, description, category, curated lines, icon), the caller's access level, a needs-attention reason, a Keboola family key and an instance-wide popularity count (hidden below 3). The React route switches from a vertical list of `SectionCard`s to the `IndexPage` archetype with `cards`, `search`, `facets`, `views`, `display.ordering` and `aside`, reusing the existing connect/disconnect controls inside the panel.

**Tech Stack:** FastAPI + Pydantic, DuckDB/Postgres repositories through `*_repo()` factories, React + TanStack Router/Query, the pattern catalogue in `web/src/patterns/`.

**Spec:** `docs/superpowers/specs/2026-10-19-connections-marketplace-design.md` (read it in full; the "Rules settled during the builder check" section is binding).

## Global Constraints

- No comments in added or changed code (CLAUDE.md "No comments in code").
- No new environment variable, `instance.yaml` key or Terraform variable.
- App-state through `*_repo()` factories; a method added to a frozen DuckDB↔PG pair lands on both files with a case in its contract test.
- Tests are the exception: only the tests named in this plan (basic coverage + contract case). **No test runs on this machine** (product owner's rule: local runs overload the laptop): write the tests, push, GitHub CI runs them. Lint and type checks are allowed: `ruff check`, `mypy` on touched files, `pnpm --dir web check`.
- No `Co-Authored-By` trailer and no AI attribution in commits or the PR body.
- UI copy is English; never the words "marketplace" or "connector".
- Popularity threshold: counts below **3** are never sent to the browser.
- `Popular`: the **3** most-connected tools on the instance, each with at least **3** users.
- Status words: only existing `StatusMark` words; `Connected`, `Not connected`, `API key`, `Popular`, `New` are `Badge`s; problems are **Needs you** + reason (`Sign in again`, `Setup incomplete`, `No longer available to you`).
- Customer-specific content never appears in shipped files (catalog JSON, copy, fragments).

## Review Focus

1. A tool used by exactly 3 people shows "Used by 3 colleagues"; by 2 shows `New` and no number, including in the API payload (no count leaks in JSON).
2. A member whose grant has write tools withheld (member access without `--allow-writes`) sees `View only`, never `Can make changes`.
3. A per-user source with a URL that matches no catalog entry still renders: readable name from the source name, monogram, category `Other`.
4. Five regional Keboola sources render as one card; a user connected to two regions sees "2 projects connected", and popularity counts each user once.
5. An admin sees sources granted to nobody only in the collapsed "Not offered to anyone yet" section, never in the main grid.

Each line has its test in the owning task (Task 3 for 1–5 on the API side, Task 4 for 4–5 in the UI model).

---

### Task 1: Catalog copy, Gmail entry and catalog helpers

**Files:**
- Modify: `src/mcp_catalog_data.json` (add optional fields to entries; add a `gmail` entry)
- Modify: `src/mcp_catalog.py`
- Create: `app/web/static/icons/mcp/gmail.svg`

**Interfaces:**
- Produces in `src/mcp_catalog.py`:
  - `catalog_entry_by_slug(slug: str) -> dict | None`
  - `catalog_family(entry: dict | None) -> str | None` — returns `"keboola"` when `entry["slug"]` starts with `"keboola-"`, else `None`.
  - `family_member_label(entry: dict) -> str` — `"Keboola (EU / AWS)"` → `"EU / AWS"`.
  - `readable_source_name(name: str) -> str` — `"google_gmail"` → `"Google gmail"`, `"keboola_crm"` → `"Keboola crm"` (underscores/hyphens to spaces, first letter upper, rest unchanged).
- Optional entry fields (all English, generic): `can_do_read: list[str]`, `can_do_write: list[str]`, `cannot_do_read: str`, `example_question: str`, `summary: str` (the card's one sentence; falls back to `description`).

- [ ] **Step 1:** Add the `gmail` entry: slug `gmail`, name `Gmail`, description "Search, read and draft email in Gmail.", category `Productivity`, endpoint `https://gmailmcp.googleapis.com/mcp/v1`, transport `http`, auth_type `oauth`, docs_url `https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server`, verified_note stating it is Google's first-party server in the Workspace Developer Preview.
- [ ] **Step 2:** Add `summary`, `can_do_read`, `can_do_write`, `cannot_do_read`, `example_question` to: `gmail`, `google-calendar`, `github`, `linear`, `slack`, `atlassian`, `google-drive` and the five `keboola-*` entries. Plain language, user-facing, e.g. Gmail: summary "Find emails and threads and catch up on what needs a reply."; can_do_read ["Search your email and read threads", "Read your labels and drafts"]; cannot_do_read "Agnes cannot send, delete or move email."; example_question "Which emails from customers this week still need a reply?".
- [ ] **Step 3:** Create `gmail.svg` (24×24 viewBox, the multicolour Gmail "M", same style as `google-calendar.svg`).
- [ ] **Step 4:** Implement the four helpers in `src/mcp_catalog.py`; keep `load_catalog()` validation tolerant of the new optional keys.
- [ ] **Step 5:** Verify: `python3 -c "from src.mcp_catalog import *; e=match_catalog_entry('https://gmailmcp.googleapis.com/mcp/v1'); print(e['slug'], family_member_label(catalog_entry_by_slug('keboola-eu-aws')), catalog_family(catalog_entry_by_slug('keboola-us-aws')), readable_source_name('google_gmail'))"` prints `gmail EU / AWS keboola Google gmail`.
- [ ] **Step 6:** Commit `feat(connections): catalog copy and Gmail entry`.

### Task 2: Popularity counts

**Files:**
- Modify: `src/repositories/mcp_user_oauth_tokens.py`, `src/repositories/mcp_user_oauth_tokens_pg.py`
- Modify: `src/repositories/source_user_credentials_pg.py`
- Create: `app/services/connection_popularity.py`
- Test: `tests/db_pg/test_mcp_oauth_contract.py` (one new case)

**Interfaces:**
- Produces:
  - `MCPUserOAuthTokenRepository.list_for_source(source_id: str) -> list[dict]` and the PG twin, each dict `{"user_id": str, "expires_at": datetime | None, "has_refresh_token": bool}`. No token values.
  - `SourceUserCredentialsPgRepository.list_connected_user_ids(connection_key: str) -> list[str]` (rows whose status is connected).
  - `app/services/connection_popularity.py`:
    - `POPULARITY_MIN_USERS = 3`, `POPULAR_TOP_N = 3`
    - `source_user_ids(source: dict) -> set[str]` — OAuth sources: users whose row is usable by the same rule as `app/api/mcp_policy.py::oauth_connection_usable` (no expiry or future expiry, or expired with a refresh token while `mcp_source_oauth_clients_repo().get(source_id)` exists), computed from `list_for_source` without per-user calls; secret sources: `set(per_user_secrets_repo().list_for_source(id))`.
    - `credential_user_ids(connection_key: str) -> set[str]` — empty set when the backend is DuckDB (`RequiresPostgresBackend`).
    - `visible_count(user_ids: set[str]) -> int | None` — `None` when `len < POPULARITY_MIN_USERS`.
    - `popular_keys(counts: dict[str, int]) -> set[str]` — top `POPULAR_TOP_N` keys by count among those with count ≥ `POPULARITY_MIN_USERS`, ties by key.

- [ ] **Step 1: Contract case** in `tests/db_pg/test_mcp_oauth_contract.py`: `test_user_tokens_list_for_source_returns_users_without_secrets` — upsert tokens for (s1,u1,refresh), (s1,u2,no refresh, expired), (s2,u1); assert `list_for_source("s1")` has exactly u1 and u2 with `has_refresh_token` True/False, no key containing `token` other than `has_refresh_token`, and `list_for_source("s3") == []`. Runs on both engines via the existing fixture.
- [ ] **Step 3:** Implement both repo methods and the PG-only credentials method.
- [ ] **Step 5:** Implement `app/services/connection_popularity.py`.
- [ ] **Step 6:** Commit `feat(connections): instance-wide connection counts`.

### Task 3: Enrich `GET /api/me/connections`

**Files:**
- Modify: `app/services/per_user_connections.py` (`connection_statuses`)
- Modify: `app/api/source_credentials.py` (`connection_cards`)
- Modify: `app/api/me.py` (`MyConnectionSource`, `MySourceCredential`, `MyConnectionsResponse`)
- Regenerate: `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` via `make update-openapi-snapshot`
- Test: `tests/test_me_connections_page.py` (extend)

**Interfaces:**
- Consumes: Task 1 helpers, Task 2 service.
- Produces, new fields on `MyConnectionSource` (all with defaults so old clients keep working):
  - `display_name: str`, `summary: str`, `category: str` (catalog category or `"Other"`), `catalog_slug: str | None`, `has_icon: bool`
  - `can_do: list[str]`, `cannot_do: str`, `example_question: str` (picked by access level; empty when none)
  - `access_level: Literal["view", "change"] | None`
  - `attention: Literal["sign_in_again", "setup_incomplete", "no_longer_available"] | None`
  - `family: str | None`, `family_label: str | None` (region label for Keboola members)
  - `user_count: int | None` (None below threshold), `popular: bool`
  - `offered: bool` (False only for admin-visible sources granted to nobody)
- New fields on `MySourceCredential`: `display_name`, `summary`, `category` (`"Data"`), `user_count: int | None`, `popular: bool`.
- `popular` is computed over one combined map of sources (Keboola family members merged under key `family:keboola`) and credentials (`credential:<connection>`).

Rules (from the spec): access level from `visible_passthrough_sources(user)` tool `allowed` + `mutating`; `attention` = `sign_in_again` when `stored and not has_secret`, `setup_incomplete` when `has_secret and not has_tools`, `no_longer_available` when `stored and not can_act`; `offered` = source has any tool grant or member access to any group (admins only can see `offered=False`).

- [ ] **Step 1: Tests** in `tests/test_me_connections_page.py` (extend `_seed`, reuse `seeded_app`):
  - `test_connections_carry_catalog_copy_and_access_level` — a source with URL `https://gmailmcp.googleapis.com/mcp/v1` granted read-only to the analyst returns `display_name == "Gmail"`, `category == "Productivity"`, `access_level == "view"`, `can_do` equal to the catalog `can_do_read`; a source with an unknown URL `https://example.com/mcp` named `team_wiki` returns `display_name == "Team wiki"`, `category == "Other"`, `catalog_slug is None`.
  - `test_popularity_hidden_below_three_users` — three users with secrets on source A, two on source B: A has `user_count == 3`, B has `user_count is None` and the raw response text contains no `"user_count": 2`.
  - `test_write_tools_withheld_reads_as_view_only` — a source with one mutating tool granted to the analyst's group without `allow_mutating` returns `access_level == "view"`.
- [ ] **Step 3:** Implement the fields in `connection_statuses`, `connection_cards` and the Pydantic models.
- [ ] **Step 4:** `ruff check` and `mypy` on the touched Python files → clean. Tests run in CI.
- [ ] **Step 5:** `make update-openapi-snapshot`; confirm `git diff --stat` shows only `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` from it.
- [ ] **Step 6:** Commit `feat(connections): catalog copy, access level and popularity on /api/me/connections`.

### Task 4: React marketplace page

**Files:**
- Modify: `web/src/routes/me/connections.tsx`
- Create: `web/src/features/my-connections/model.ts` (pure: grouping, filtering, sorting, view counts)
- Create: `web/src/features/my-connections/toolCard.tsx` (card factory for `IndexPage` `cards`)
- Create: `web/src/features/my-connections/ToolPanel.tsx` (aside content)
- Create: `web/src/features/my-connections/Popularity.tsx` (the "Used by N colleagues" line + strength bar)
- Modify: `web/src/features/my-connections/ConnectionCard.tsx` (`ConnectionSignIn` copy: replace the admin wording with "Your administrator has not enabled any actions yet."; admins keep a link to `/admin/mcp-sources/<id>`)
- Test: `web/src/routes/me/connections.test.tsx` (update)

**Interfaces:**
- Consumes: the Task 3 schema types (`components['schemas']['MyConnectionSource']`, `MySourceCredential`).
- Produces in `model.ts`:
  - `type ToolItem = { key: string; kind: 'source' | 'family' | 'credential'; name: string; summary: string; category: string; slug: string | null; hasIcon: boolean; userCount: number | null; popular: boolean; access: 'view' | 'change' | null; state: 'connected' | 'not_connected' | 'api_key' | 'needs_you'; reason: string | null; members: ConnectionSource[]; credential?: SourceCredential; offered: boolean }`
  - `toToolItems(data: MyConnections) -> ToolItem[]` — merges sources sharing `family` into one `kind: 'family'` item (name "Keboola projects", userCount from the first member's family count, state `connected` when any member is connected, reason "N projects connected" handled in the card).
  - `viewCounts(items) -> { all: number; connected: number; attention: number }`
  - `byPopularity(a, b)` — `userCount ?? 0` desc, then name.
- Page composition (reference: `web/src/routes/admin/data-sources.tsx` + `web/src/features/admin-data-sources/columns.tsx`):
  - `IndexPage` `header` title "Connect your tools", subtitle from the spec.
  - `search` over name, summary, category.
  - `views`/`viewsModel` tabs `All`, `Connected`, `Needs attention` (count) with `?view=` in the URL.
  - `facets`: one facet `category`.
  - `display.ordering`: `Most popular` (default, `byPopularity`), `Name`.
  - `cards={{ card: toolCard, defaultView: 'cards', switchable: false }}`; each card is an `IndexCardLink` with `media` = `McpIcon`, badges (`Connected`/`Not connected`/`API key`, `Popular`, `New`), `StatusMark` **Needs you** + reason when `state === 'needs_you'`, the summary, `Popularity`, access text `View only`/`Can make changes`, one action.
  - `aside` opened by `?tool=<key>`: `lead` `McpIcon` size 54, title, subtitle "category · Used by N colleagues"; content `ToolPanel`: "What Agnes can do" list, `cannot_do` sentence for view-only, "Try asking" example, sign-in note, the existing `ConnectionSignIn` for sources / the `SourceCredentialCard` actions for credentials, "Try in chat" (`chatHref(example_question)`) when connected, collapsed "Technical details". Family items list each member with `family_label` and its own `ConnectionSignIn`.
  - Admin-only collapsed section "Not offered to anyone yet" below the grid for `offered === false` items.
  - Keep the existing connect banner (`notice`) and the `connected`/`connect_error`/`retry` search params.

- [ ] **Step 1: Tests** in `connections.test.tsx` (replace assertions that pinned the old list layout; keep the banner tests):
  - renders one card per tool with the display name, and one "Keboola projects" card for two `family: 'keboola'` sources;
  - a source with `user_count: null` shows `New` and no "Used by";
  - the `Needs attention` tab count equals the number of items with `attention`;
  - an admin sees an `offered: false` source only under "Not offered to anyone yet".
- [ ] **Step 3:** Implement `model.ts`, `Popularity.tsx`, `toolCard.tsx`, `ToolPanel.tsx`, the route, and the `ConnectionSignIn` copy change.
- [ ] **Step 4:** `pnpm --dir web check` → clean. Vitest runs in CI.
- [ ] **Step 5:** Read `web/src/patterns/README.md` and `.claude/skills/agnes-conventions/references/ui.md` before the first UI edit (the UI review gate refuses edits otherwise); run the `agnes-reviewer-ui` agent on the diff before committing and fix what it reports.
- [ ] **Step 6:** Commit `feat(connections): tool grid with popularity and side panel`.

### Task 5: Docs, changelog, glossary, verification

**Files:**
- Create: `app/user_docs/connect-your-accounts.md` (what the page is, connecting with one click, API-key tools, what "Used by N colleagues" means and that names are never shown, View only vs Can make changes, Needs you reasons); link it from `app/user_docs/getting-started.md` where `/me/connections` is mentioned.
- Modify: `app/user_docs/connect-bigquery-account.md` (page now shows a card; wording only where it describes the old layout).
- Create: `changelog.d/connections-tool-grid.md` (`### Changed`: My connections is a searchable grid of tools with popularity and a details panel; `### Added`: Gmail in the MCP catalog).
- Check `GLOSSARY.md` with the `agnes-domain-language` skill for "Access level"/popularity wording; add an entry only if a new user-visible term remains.

- [ ] **Step 1:** Write the docs page and fragment.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py` → clean. Test lanes run in CI.
- [ ] **Step 4:** Drive the page with the `verify-agnes-app` skill: seed per-user sources (Gmail URL, a Keboola pair, an unknown URL) and four users, open `/me/connections` as analyst and as admin, capture screenshots for the PR.
- [ ] **Step 5:** Commit `docs(connections): user guide for the tool grid`.
