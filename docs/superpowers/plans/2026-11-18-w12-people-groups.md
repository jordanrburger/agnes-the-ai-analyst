# Groups in People (TEAG-1705 W12) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a person's access groups on their card, panel, profile and hover preview, give every visible group a page with its members, add a Group lens to the org chart, and let an admin unlist groups from People.

**Architecture:** One new module, `src/people/groups.py`, decides which groups a viewer sees (Everyone, service-account groups, Super Admin, protected and unlisted rules), how a group is labelled and where it comes from, and who counts as a member (active people, minus `people.hidden_groups`). The person card (`enrich`), two new read routes in `app/api/people.py`, the reporting-lines lens, the CLI, MCP and the web all read through it. It only calls existing repository methods, so no DuckDB↔Postgres pair changes and no migration.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, Postgres repositories; Typer CLI; MCP foundation tools; React 19, TanStack Router/Query, `@keboola/design`, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-18-people-groups-design.md` (calls 1–9 included)

## Global Constraints

- Everything sits behind the existing `people` switch (`require_people`, `PEOPLE_ONLY_PERSON_FIELDS`, `PEOPLE_TOOL_NAMES`, `_ONLY_WHEN_RULES`). No new switch, no migration, no new repository method.
- No comments in code (rule 2). One changelog fragment `changelog.d/teag-1705-people-groups.md` (rule 3). Domain words from `GLOSSARY.md` (rule 17). Every new route: an explicit auth dependency (`get_current_user` + `require_people`) and a `READ_POSTURE` action (rule 7). REST, CLI, MCP and docs land together (rule 8).
- Wire values, verbatim: `origin` ∈ `google`, `okta`, `microsoft`, `keboola`, `agnes`; lens `highlight=access_group` with `access_group=<group id>`; refusal `404 people_group_not_found` for an unlisted, excluded or unknown group, the same body for all three; instance key `people.unlisted_groups` (a list of group ids or exact Group Keys, default `[]`, `chips` control, read on every call with `get_value("people", "unlisted_groups")`); members 100 a page.
- Refusal envelope: `{"detail": {"error": <code>, "message": <sentence naming the next step>}}`. New list contracts use `{"data", "has_more", "next_cursor", "total"}` built with `app.cursor.offset_envelope` and `decode_offset`.
- Who sees a group (first matching row wins):

  | Group | Shown to |
  |---|---|
  | `name == SYSTEM_EVERYONE_GROUP` (`src/db.py`) | nobody |
  | `name` starts with `OWN_GROUP_PREFIX` (`svc:`, `src/service_accounts.py`), or `owner_id` is a service account | nobody |
  | `_hidden_from_viewer(g, viewer.super_admin)` (`app/api/access.py`, the Super Admin group) | a super admin session only |
  | in `protected_group_ids(groups)` (`app/auth/super_admin.py`; non-empty only in super-admin mode) | a super admin session only |
  | id or `name` in `people.unlisted_groups` | an admin session (`is_admin_session`), marked `unlisted: true`; everyone else `404 people_group_not_found` |
  | any other | everyone signed in |

  `viewer.admin = app.auth.access.is_admin_session(user)`, `viewer.super_admin = app.auth.super_admin.is_super_admin_session(user)`, both on the raw principal, so an agent session is never either.
- A member is an account in `src/people/search.py` `active_people()` (a person, not deactivated) whose id and email are not in `hidden_people()`. The Super Admin group's set is `list_super_admin_members()` ∪ `listed_super_admin_accounts(...)` before those filters (call 9); every other group's is `user_group_members_repo().list_active_member_ids_by_group(ids)`.
- `origin` (first match): `okta` when `created_by == OKTA_ADDED_BY` or `name` starts `okta:`; `microsoft` when `created_by` ∈ {`ENTRA_ADDED_BY`, `system:sharepoint-acl-sync`} or `name` starts `entra:`; `google` when `app.api.access._derive_origin(g) == "google_sync"`; `keboola` when `created_by == MEMBERSHIP_ADDED_BY` (`app/auth/keboola_provisioning.py`); else `agnes`. `label` is `app.api.access._display_name(g)` (system groups by `group_display_name`, Okta and Entra by `group_labels.display_name`, Google by its local part), so People and the admin pages name a group alike. Both are imported lazily inside functions, as `app/api/users.py` does.
- Web: chips are `ResourceChip kind="group"` (D33, D42); the chart lens is `?group=access_group&access_group=<id>` on the Org chart only; pages `/people/groups` and `/people/groups/$id` are `IndexPage`s; UI words: section and page **Groups**, view **Group**, mark **Unlisted**, origins **Google Workspace**, **Okta**, **Microsoft Entra ID**, **Keboola**, **Agnes**.
- Commands (run from the worktree root `.worktrees/w12-people-groups`; `V=/private/tmp/claude-501/-Users-zdeneksrotyr-Sources-VsCode-component-factory-tmp-oss--claude-worktrees-agnes-audio-playback-e17159/ee933106-ab12-4e39-9a94-f3d330a666c4/scratchpad/venv`):
  - `PYTEST <paths> [-k K]` = `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest <paths> -n 4 -q -p no:cacheprovider`
  - `RUFF <files>` = `$V/bin/ruff check <files> && $V/bin/ruff format --check <files>`
  - `SYNCMAP` = `PYTHONPATH=$PWD $V/bin/python scripts/verify_syncmap.py`
  - `OPENAPI` = `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD $V/bin/python scripts/generate_openapi.py > tests/snapshots/openapi.json && (cd web && node scripts/generate-api.mjs api)`
  - in `web/`: `TSC` = `./node_modules/.bin/tsc --noEmit -p .`, `VITEST <paths>` = `./node_modules/.bin/vitest run <paths>`, `OXFMT <files>` = `./node_modules/.bin/oxfmt --check <files>`, `TSR` = `./node_modules/.bin/tsr generate` (pnpm refuses here).
  - Never the full suite (disk is nearly full). Stage explicit paths; no `git stash`.

## Review Focus

1. An agent session (MCP, chat) reads a card or a group for an admin owner: it sees exactly what a plain person sees, no unlisted or protected group and `unlisted` never true. Test in Task 1.
2. A group whose members are all left out by `people.hidden_groups` is listed with `member_count: 0` and its page answers 200 with no members, never 404 (call 7). Test in Task 2.
3. `people.unlisted_groups` names a group by id, by Group Key, and a key that names nothing: the first two unlist it, the third changes nothing and raises nothing. Test in Task 1.
4. Two visible groups share a label (a Google and an Okta "Finance"): `agnes directory group Finance` lists both ids and exits 1 instead of opening one. Test in Task 4.
5. The lens for a group with members outside the directory, hidden or deactivated: `highlight_total` counts only nodes the chart can draw, so the web's "N members" never claims people it cannot show. Test in Task 3.

---

### Task 1: Group rules and a person's groups on the card

**Files:**
- Create: `src/people/groups.py`
- Modify: `app/api/people_models.py` (new `GroupOrigin`, `PersonGroupOut`), `app/api/directory.py` (`DirectoryPerson.groups`, `PEOPLE_ONLY_PERSON_FIELDS`, `get_directory_person`), `src/people/cards.py` (`enrich`), `app/api/admin.py` (`_KNOWN_FIELDS["people"]["unlisted_groups"]`), `app/api/server_config_layout.py` (`people.unlisted_groups` entry; add it to the `("people.hidden_groups", "people.handover_after_hours")` `_ONLY_WHEN_RULES` tuple)
- Test: `tests/db_pg/test_people_api_pg.py` (new class `TestPeopleGroups` and helper `_groups_world`)

**Interfaces:**
- Produces in `src/people/groups.py`:
  - `MEMBERS_PAGE = 100`; `class PeopleGroupNotFound(LookupError)`
  - `@dataclass(frozen=True) class GroupViewer: admin: bool; super_admin: bool`; `def viewer_of(user: Any) -> GroupViewer`
  - `def unlisted_group_keys() -> list[str]` (same coercion as `hidden_group_keys()` in `src/people/hidden.py`)
  - `def group_origin(group: Mapping[str, Any]) -> str`; `def group_label(group: Mapping[str, Any]) -> str`; `def group_description(group: Mapping[str, Any]) -> str | None` (`group_display_description(g)`, but `None` for an Okta or Entra group whose `group_labels.directory_name(g)` is set, since that description is the label or the mirror text)
  - `@dataclass(frozen=True) class GroupRules: groups: dict[str, dict[str, Any]]; excluded: frozenset[str]; unlisted: frozenset[str]; viewer: GroupViewer` with `def shown(self, group_id: str) -> bool`
  - `def group_rules(viewer: GroupViewer) -> GroupRules` (one `user_groups_repo().list_all()`; `users_repo().list_service_accounts()` only when some group has an `owner_id`; `protected_group_ids` only when not `viewer.super_admin`)
  - `def person_groups(card: Mapping[str, Any], viewer: GroupViewer) -> list[dict[str, Any]]`: `[]` without `card["user_id"]`; else one `list_groups_with_meta_for_user(user_id)` passed through `with_listed_super_admin_membership({"id": user_id, "email": card["email"]}, rows)`, kept where `rules.shown`, each `{"id", "label", "origin", "unlisted"}`, sorted by `fold(label)` then id
- Produces on the wire: `DirectoryPerson.groups: list[PersonGroupOut]` (`id: str`, `label: str`, `origin: GroupOrigin`, `unlisted: bool = False`), absent while People is off.

- [ ] **Step 1: Write the failing tests.** `_groups_world(tmp_path, monkeypatch, pg_engine, sections: dict | None = None) -> SimpleNamespace` builds on `_client` and `_seed_directory`, then: account `gone1`/`gone@test.com` deactivated (`users_repo().update("gone1", active=False)`); groups `Finance` (description "Finance team", members admin1, analyst1, petra1, loner1, gone1), `Guests` (petra1), `Secret` (analyst1), `okta:00gsales` (`created_by="system:okta-sync"`, description "Sales EMEA", member analyst1), `own_group_name("bot")` (analyst1), and analyst1 added to `user_groups_repo().ensure_system("Everyone", "System: everyone")`; `_set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"], "unlisted_groups": ["Secret"]}, **(sections or {})})`. It returns the client, tokens `admin`, `analyst`, `petra` and the group ids.
  - `test_a_card_lists_the_persons_groups_with_label_and_origin`: petra reads analyst's card → `[(g["label"], g["origin"]) for g in card["groups"]] == [("Finance", "agnes"), ("Sales EMEA", "okta")]` (Everyone, `svc:bot` and Secret absent) and every group's keys are `{"id", "label", "origin", "unlisted"}`; loner's card has `in_directory` false and labels `["Finance"]`; admin's card read by analyst has `"Admin"` among its labels (call 3); with `_set_switches(tmp_path, people=False)` the card has no `groups` key.
  - `test_an_unlisted_group_is_off_every_card_but_marked_for_an_admin`: analyst's own card has no Secret (call 8); admin reads analyst's card → Secret with `unlisted: True`; with `unlisted_groups: [<okta id>]` analyst's card loses Sales EMEA; with `unlisted_groups: ["Nope"]` analyst reads `["Finance", "Sales EMEA"]` and nothing errors.
  - `test_protected_groups_on_a_card_are_for_a_super_admin_only`: sections `{"people": {"hidden_groups": [], "unlisted_groups": []}, "access": {"super_admin_enabled": True, "super_admins": ["admin@test.com"]}}` and `app.auth.super_admin.add_super_admin_member("petra1", "super_admin", "test")`; analyst reads petra's card → no `Super admin`; analyst reads admin's card → no `Content admin`; admin reads petra's card → `Super admin` present (call 6, 9).
  - `test_an_agent_session_reads_groups_as_a_person`: `client.app.dependency_overrides[get_current_user]` returns an `AgentPrincipal` owned by admin1 (shape as in `test_hidden_groups_leave_people_out...`); analyst's card read through it has labels `["Finance", "Sales EMEA"]` and no group with `unlisted` true; remove the override in `finally`.
- [ ] **Step 2: Run them and see them fail.** Run: `PYTEST tests/db_pg/test_people_api_pg.py -k TestPeopleGroups` — Expected: FAIL (`groups` missing on the card).
- [ ] **Step 3: Implement `src/people/groups.py`** per the Interfaces and the visibility, origin and label rules in Global Constraints. `shown(gid)` is `gid in groups and gid not in excluded and (gid not in unlisted or viewer.admin)`; `excluded` holds Everyone, `svc:` and service-account-owned groups, the Super Admin group unless `viewer.super_admin`, and protected groups unless `viewer.super_admin`.
- [ ] **Step 4: Wire the card.** `PersonGroupOut` and `GroupOrigin = Literal["google", "okta", "microsoft", "keboola", "agnes"]` in `people_models.py`; `DirectoryPerson.groups: list[PersonGroupOut] = Field(default_factory=list, description=...)` naming the visibility rules in one sentence; `"groups"` added to `PEOPLE_ONLY_PERSON_FIELDS`; `enrich` sets `card["groups"] = person_groups(card, viewer_of(user))` after its `if not owner_id: return card`; `get_directory_person`'s non-dict branch sets the same with `viewer_of(user)`; its docstring gains one sentence on `groups`.
- [ ] **Step 5: Declare the setting.** `_KNOWN_FIELDS["people"]["unlisted_groups"]`: `kind "array"`, `item_kind "string"`, default `[]`, hint "Groups, by id or name, that the People section does not show: not on cards, in the group list or on the chart, for their members too. Admins with admin rights active still see them, marked Unlisted. Unlike hidden_groups, the members stay listed. Read on every call." Layout entry `people.unlisted_groups`: label "Groups not shown in People", area `privacy`, group `Optional pages`, tier `advanced`, control `chips`, help "These groups do not appear in People, for their members either; admins see them marked Unlisted. To leave a group's members out of People, use Groups left out of the People section."
- [ ] **Step 6: Run the tests and see them pass**, plus the settings guards. Run: `PYTEST tests/db_pg/test_people_api_pg.py tests/test_server_config_layout.py tests/test_admin_server_config_known_fields.py` — Expected: PASS. `RUFF src/people/groups.py src/people/cards.py app/api/directory.py app/api/people_models.py app/api/admin.py app/api/server_config_layout.py tests/db_pg/test_people_api_pg.py` — clean.
- [ ] **Step 7: Commit** those files — `feat(people): a person's groups on the card, people.unlisted_groups`.

### Task 2: The group list and group page routes

**Files:**
- Modify: `src/people/groups.py` (list and page), `app/api/people_models.py`, `app/api/people.py` (two routes, `_group_not_found()`), `src/audit_events.py` (`CATALOG`), `src/audit_posture.py` (`READ_POSTURE`), `src/people/tree.py` (rename `_photo_possible` → `photo_possible`, one caller), `docs/api-reference.md` (People section: paragraph + the two paths in its list), `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` (generated)
- Test: `tests/db_pg/test_people_api_pg.py` (`TestPeopleGroups`), `tests/db_pg/test_endpoints_smoke.py` (`TestPeopleAndCapabilitiesSmoke.test_round_trip`), `tests/db_pg/test_get_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`)

**Interfaces:**
- Consumes: Task 1 `GroupViewer`, `viewer_of`, `group_rules`, `group_label`, `group_origin`, `group_description`, `MEMBERS_PAGE`, `PeopleGroupNotFound`.
- Produces in `src/people/groups.py`:
  - `def list_groups(viewer: GroupViewer, *, q: str, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]` — shown groups as rows `{"id", "name", "label", "origin", "description", "member_count", "unlisted"}`, every `terms(q)` in `fold(label + name + description)`, sorted by `fold(label)` then id; counts from one `list_active_member_ids_by_group` over the shown ids and one `active_people()`
  - `def group_page(group_id: str, viewer: GroupViewer, *, q: str, limit: int, offset: int) -> tuple[dict[str, Any], list[dict[str, Any]], int]` — the row, one page of member rows, the members total after `q`; raises `PeopleGroupNotFound` unless `rules.shown(group_id)`
  - `def group_member_emails(group_id: str, viewer: GroupViewer) -> frozenset[str]` — normalized emails of the members; same raise
  - member row: `{"email", "user_id", "name", "in_directory", "title", "unit", "unit_path", **status_fields(account, stale), "has_photo"}`, sorted by `fold(name or email)` then email; `q` matches name, email local part, title and unit path; attributes from one `directory_repo().attributes_by_email(<member emails>)`, `not_reported_by_email` and `tree.photo_possible` for the page's emails only
- Produces in `app/api/people_models.py`: `PeopleGroupRow(PersonGroupOut)` (+ `name: str` described as the Group Key, `description: str | None`, `member_count: int`), `PeopleGroupList` (`data`, `has_more`, `next_cursor`, `total`), `PeopleGroupMember`, `PeopleGroupMembers` (`data: list[PeopleGroupMember]`, `has_more`, `next_cursor`, `total`), `PeopleGroupDetail(PeopleGroupRow)` (+ `members: PeopleGroupMembers`).
- Produces in `app/api/people.py`:
  - `GET /api/directory/groups` → `list_people_groups(q: str = Query("", max_length=200), limit: int = Query(50, ge=1, le=200), cursor: str | None = None, user=Depends(get_current_user), _gate=Depends(require_people)) -> dict`
  - `GET /api/directory/groups/{group_id}` → `get_people_group(group_id: str = Path(min_length=1, max_length=200), q: str = Query("", max_length=200), limit: int = Query(MEMBERS_PAGE, ge=1, le=MEMBERS_PAGE), cursor: str | None = None, user=..., _gate=...) -> dict`
  - `def _group_not_found() -> HTTPException`: `404 {"error": "people_group_not_found", "message": "No group with that id is shown in People. List the groups you can see with GET /api/directory/groups or agnes directory groups."}`
- Audit: `CATALOG` gains `directory.groups_read` ("Someone listed the groups the People section shows.") and `directory.group_read` ("Someone read a group and its members in the People section."); `READ_POSTURE` maps the two routes to them. No `log_safe` in the handlers.

- [ ] **Step 1: Write the failing tests** in `TestPeopleGroups` on `_groups_world`:
  - `test_groups_list_counts_people_without_hidden_or_deactivated_accounts`: analyst `GET /api/directory/groups` → labels include Admin, Finance, Guests and Sales EMEA and none of Everyone, `svc:bot` or Secret (assert membership, not the exact list: startup seeds other system groups); `member_count` Admin 1, Finance 3 (admin, analyst, loner: petra hidden, gone deactivated), Guests 0 (all hidden: call 7), Sales EMEA 1; body keys `{"data", "has_more", "next_cursor", "total"}`; `q=finance team` → only Finance; `limit=1` → one row, `has_more` true, and the `next_cursor` page holds the next label in order.
  - `test_a_group_page_lists_its_members_a_page_at_a_time`: `GET /groups/<finance>` → `label` "Finance", `origin` "agnes", `member_count` 3, member emails `["admin@test.com", "analyst@test.com", "loner@test.com"]`; analyst's row has `title` "Controller", `unit_path` `["Finance", "Controlling"]`, `status` "active", `in_directory` true, `has_photo` false; loner's `in_directory` false; `limit=2` → `members.has_more` and the next cursor returns loner; `q=controller` → only analyst; `GET /groups/<guests>` → 200, `member_count` 0, `members.data == []`.
  - `test_unlisted_excluded_and_unknown_groups_answer_the_same_404`: analyst `GET /groups/<secret>`, `/<everyone>`, `/<svc>`, `/nope` → each 404 and the four bodies are equal, `detail.error == "people_group_not_found"`; the list has no Secret; admin `GET /groups/<secret>` → 200 with `unlisted` true, admin's list has Secret with `unlisted` true; admin `GET /groups/<everyone>` → 404.
  - `test_the_super_admin_group_is_shown_only_to_a_super_admin`: the super-admin sections of Task 1 and `add_super_admin_member("petra1", ...)`; analyst's list has neither `Super admin` nor `Content admin` and `GET /groups/<super admin id>` → 404; admin's list has `Super admin` with `member_count` 2 and its page lists `["admin@test.com", "petra@test.com"]`.
  - Smoke: `reads["groups"] = c.get("/api/directory/groups", headers=analyst)`, `reads["group"] = c.get("/api/directory/groups/nope", headers=analyst)`; DuckDB 501 via the existing loop; Postgres `groups` 200, `group` 404 with `detail.error == "people_group_not_found"`.
- [ ] **Step 2: Run them and see them fail.** Run: `PYTEST tests/db_pg/test_people_api_pg.py -k TestPeopleGroups` — Expected: FAIL (404 on the routes).
- [ ] **Step 3: Implement** the three functions, the models and the two routes (`offset_envelope` for the list and for `members`; `PeopleGroupNotFound` → `_group_not_found()`). Docstrings say: everyone signed in may read; which groups are never shown and to whom protected and unlisted groups are shown; who is left out of members and counts; `404 people_group_not_found` for unlisted, excluded and unknown alike; `409 people_disabled` while People is off; it grants nothing.
- [ ] **Step 4: Register the routes:** the two `CATALOG` events, the two `READ_POSTURE` entries, two `_PG_ONLY_ROUTE_EXEMPTIONS` entries worded like `GET /api/directory/reporting-lines`'s, and the api-reference paragraph plus `- /api/directory/groups` and `- /api/directory/groups/{group_id}`. Run `OPENAPI`.
- [ ] **Step 5: Run the tests and the guards.** Run: `PYTEST tests/db_pg/test_people_api_pg.py tests/db_pg/test_endpoints_smoke.py -k "Groups or PeopleAndCapabilities" tests/db_pg/test_get_status_parity_sweep.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_route_auth_guard.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py` — Expected: PASS. `SYNCMAP` — no errors (the entity-scoped WARN for `/groups/{group_id}` is expected: visibility is decided in `src/people/groups.py`; say so in the PR description).
- [ ] **Step 6: Commit** — `feat(people): group list and group page routes`.

### Task 3: The Group lens on Reporting Lines

**Files:**
- Modify: `src/people/tree.py` (`_highlight`, `reporting_lines`), `app/api/people.py` (`get_reporting_lines`), `docs/api-reference.md` (reporting-lines paragraph), `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`
- Test: `tests/db_pg/test_people_api_pg.py` (`TestPeopleGroups`)

**Interfaces:**
- Consumes: Task 2 `group_member_emails`, `_group_not_found`; Task 1 `viewer_of`.
- Produces: `reporting_lines(..., group_members: frozenset[str] | None = None)` and `_highlight(..., group_members: frozenset[str] | None = None)`; `highlight == "access_group"` matches `{PERSON + email for email in group_members}` that are in `graph.ids`, then the existing `unit` narrowing, counts and reveal apply unchanged.
- Produces on the wire: `highlight` Literal gains `"access_group"`; new query `access_group: str = Query("", max_length=200)`; refusals `422 reporting_lines_access_group_required` (lens without an id; message "Pick the group to light up: pass its id as access_group; find it with GET /api/directory/groups."), `422 reporting_lines_access_group_without_lens` (id without the lens; message "access_group only works with highlight=access_group; add it or leave access_group out."), and `_group_not_found()` for a group the caller may not see.

- [ ] **Step 1: Write the failing tests:**
  - `test_the_group_lens_marks_members_and_counts_them_below`: analyst `GET /api/directory/reporting-lines?highlight=access_group&access_group=<finance>&depth=1` → admin's node `highlight_match` true and `highlight_below == 1` (analyst; petra is hidden, loner and gone are not in the directory), `highlight_total == 2`; with `unit=Finance / Controlling` → `highlight_total == 1`; with `depth=0&reveal=true` → `highlight_revealed == 2`.
  - `test_the_group_lens_refuses_unlisted_unknown_and_missing_groups`: analyst with `<secret>` and with `nope` → 404, both bodies equal to `GET /api/directory/groups/nope`'s; `highlight=access_group` alone → 422 `reporting_lines_access_group_required`; `highlight=leads&access_group=<finance>` → 422 `reporting_lines_access_group_without_lens`; admin with `<secret>` → 200.
- [ ] **Step 2: Run them and see them fail.** Run: `PYTEST tests/db_pg/test_people_api_pg.py -k lens` — Expected: FAIL (422 on the unknown Literal value).
- [ ] **Step 3: Implement.** The route checks the two 422s, resolves `group_member_emails(access_group, viewer_of(user))` (→ `_group_not_found()`), and passes `group_members`; `tree.py` gets the new branch only. Extend the route docstring and the api-reference paragraph with `access_group`. Run `OPENAPI`.
- [ ] **Step 4: Run** `PYTEST tests/db_pg/test_people_api_pg.py -k "Highlights or TestPeopleGroups" tests/test_openapi_snapshot.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): Group lens on the reporting lines`.

### Task 4: CLI and MCP

**Files:**
- Modify: `cli/commands/directory.py` (`groups`, `group`, `reporting_lines`), `app/api/mcp/foundation_tools.py` (`directory_groups`, `directory_group`, `directory_reporting_lines`; `FOUNDATION_TOOL_NAMES`, `PEOPLE_TOOL_NAMES`), `src/audit_posture.py` (`MCP_TOOL_POSTURE`), `src/mcp_tooling.py` (`TITLE_OVERRIDES` if the parity test asks), `app/chat/runner.py` (`_READ_ONLY_FOUNDATION_MCP_TOOLS`), `tests/test_documentation_api_triple_surface.py` (two rows), `.claude/skills/agnes-conventions/references/command-ux.md` (server-only row becomes `agnes directory person|unit|units|search|capabilities|groups|group`), `docs/api-reference.md` (CLI and MCP names)
- Test: `tests/test_cli_directory_people.py`, `tests/db_pg/test_people_api_pg.py`

**Interfaces:**
- Consumes: Tasks 2 and 3 routes and fields.
- Produces:
  - `agnes directory groups [QUERY] [--limit N (1-200, 50)] [--cursor C] [--json]`, summary "List the groups People shows and how many people each has."; one line per group `"<label> (<id>) · <origin label> · <N people>"` plus `" · unlisted"`; ends with `source: server`.
  - `agnes directory group GROUP [QUERY] [--limit N (1-100, 100)] [--cursor C] [--json]`, summary "Show a group and the people in it."; `GROUP` is an id, a label or a Group Key: try `GET /api/directory/groups/{quote(GROUP, safe='')}`; on `people_group_not_found` list with `q=GROUP, limit=200` and keep rows whose `label` or `name` equals it ignoring case: one → fetch it by id, several → exit 1 with "Several groups are named <GROUP>: <label> (<id>), …; pass the id.", none → exit 1 with "No group you can see is named <GROUP>; list them with agnes directory groups.". Output: header `"<label> · <origin label> · <N people>"`, the description, one `_card(member)` line per member (+ `" · not in the directory"`), the paging hint, `source: server`.
  - `agnes directory reporting-lines --access-group ID` (implies `--highlight access_group`); `--highlight access_group` without it exits 2; `_LENSES` gains `access_group`.
  - MCP `directory_groups(query: str = "", limit: int = 50, cursor: str = "") -> dict`, `directory_group(group_id: str, query: str = "", limit: int = 100, cursor: str = "") -> dict` (`_path_segment(group_id)`), `directory_reporting_lines(..., access_group: str = "")`. Docstrings name the visibility rules, `people_group_not_found` and the sibling tool. Posture `directory.groups_read` / `directory.group_read`.

- [ ] **Step 1: Write the failing tests:**
  - CLI: add `("api_get", {"data": [], "has_more": False, "next_cursor": None, "total": 0}, ["groups"])` to `test_reads_end_with_the_server_label`; `test_groups_lists_each_group_with_its_id_source_and_count` (one Okta row, `member_count` 3, `unlisted` true → the call carries `q=sal` and the output has `Sales EMEA (g1) · Okta · 3 people · unlisted`); `test_group_resolves_a_name_and_asks_for_the_id_when_two_share_it` (a fake `api_get` by path: `/groups/Finance` → 404 `people_group_not_found`, `/groups?q=Finance` → two rows labelled Finance, g1 and g2 → exit 1 naming both ids; with one row → `/groups/g1` is fetched and the member lines print, ending `source: server`); `test_reporting_lines_access_group_implies_the_lens` (params carry `highlight=access_group` and `access_group=g1`; `--highlight access_group` alone exits 2).
  - MCP: `test_the_mcp_group_tools_read_as_the_person_and_leave_unlisted_groups_out` on `_groups_world`: `foundation_tools._self_call_client` replaced by a client whose `get(url, headers=None, params=None, timeout=None)` forwards `urlsplit(url).path` and `params` to the TestClient with the analyst's bearer and wraps the answer in `httpx.Response(..., request=httpx.Request("GET", url))`; `asyncio.run(mcp_http.mcp.call_tool("directory_groups", {}))` has Finance and no Secret; `call_tool("directory_group", {"group_id": <secret>})` raises with `people_group_not_found` in its text (`pytest.importorskip("mcp")`, `_current_token` set and reset as in `tests/db_pg/test_artifact_page_links_pg.py`).
- [ ] **Step 2: Run them and see them fail.** Run: `PYTEST tests/test_cli_directory_people.py` and `PYTEST tests/db_pg/test_people_api_pg.py -k mcp` — Expected: FAIL.
- [ ] **Step 3: Implement** the commands, the tools and the registrations listed under Files.
- [ ] **Step 4: Run** `PYTEST tests/test_cli_directory_people.py tests/test_cli_help_panels.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_audit_route_posture.py` and `PYTEST tests/db_pg/test_people_api_pg.py -k TestPeopleGroups` — Expected: PASS. `SYNCMAP` — no errors. `RUFF` on the touched Python files — clean.
- [ ] **Step 5: Commit** — `feat(people): groups in the CLI and MCP`.

### Task 5: Group chips on the person panel, the profile and the hover card

**Files:**
- Create: `web/src/features/people/GroupChips.tsx`, `web/src/features/people/GroupChips.test.tsx`
- Modify: `web/src/features/people/model.ts`, `web/src/features/people/api.ts`, `web/src/features/people/PersonPanel.tsx` (`Facts`), `web/src/features/people/PersonSections.tsx` (`personSections`), `web/src/features/people/PeopleTable.tsx` (`PersonCardPreview`), `web/src/features/people/PersonPanel.test.tsx`

**Interfaces:**
- Consumes: `components['schemas']['PersonGroupOut' | 'PeopleGroupRow' | 'PeopleGroupList' | 'PeopleGroupDetail' | 'PeopleGroupMember']` from Task 2's regenerated schema.
- Produces in `model.ts`: `PersonGroup`, `PeopleGroupRow`, `PeopleGroupList`, `PeopleGroupDetail`, `PeopleGroupMember` (schema aliases), `GroupOrigin = PersonGroup['origin']`, `GROUP_ORIGIN_LABELS: Record<GroupOrigin, string>` (`google` Google Workspace, `okta` Okta, `microsoft` Microsoft Entra ID, `keboola` Keboola, `agnes` Agnes), `GROUPS_PATH = '/people/groups'`, `groupHref(id: string): string` (`/people/groups/${encodeURIComponent(id)}`), and `DirectoryPerson.groups?: PersonGroup[]`.
- Produces in `api.ts` (used by Tasks 6 and 7): `interface GroupsQuery { q?: string; limit?: number; cursor?: string | null }`, `groupsKey(query: GroupsQuery)`, `groupKey(id: string, query: GroupsQuery)`, `GROUPS_PAGE = 50`, `GROUP_MEMBERS_PAGE = 100`, `peopleApi.groups(query: GroupsQuery): Promise<PeopleGroupList>`, `peopleApi.group(id: string, query: GroupsQuery): Promise<PeopleGroupDetail>`.
- Produces in `GroupChips.tsx`: `GroupChips({ groups, max, moreHref, size = 'sm' }: { groups: readonly PersonGroup[]; max?: number; moreHref?: string; size?: 'sm' | 'md' })` — one `ResourceChip kind="group"` per group (`name` label, `href` `groupHref(id)`, `title` "label · origin label"), an unlisted one followed by `Badge` "Unlisted" (`gray-inverse`), and past `max` one `ResourceChip.More` (`+N more`) linking to `moreHref`.

- [ ] **Step 1: Write the failing tests.** `GroupChips.test.tsx`: five groups with `max={3}` and `moreHref="/people/ann%40x.com"` → three links to `/people/groups/g1..g3` and `+2 more` linking to the profile; an unlisted group shows `Unlisted`; no `max` shows all five. `PersonPanel.test.tsx`: `it('lists the groups after Capabilities')` — a person with two groups shows a **Groups** heading after **Capabilities** with both chips; none shows no heading.
- [ ] **Step 2: Run them and see them fail.** Run in `web/`: `VITEST src/features/people/GroupChips.test.tsx src/features/people/PersonPanel.test.tsx` — Expected: FAIL.
- [ ] **Step 3: Implement.** Panel: `SidePanelSection title="Groups"` right after Capabilities, only with groups. Profile: section `{ id: 'groups', title: 'Groups', frame: false, body: <GroupChips groups={person.groups} size="md" /> }` after Capabilities, only with groups. Hover card: inside `PersonCardPreview`, for a person row, a `CardGroups` part that reads the person through `useQuery({ queryKey: personKey(email), queryFn: () => peopleApi.person(email) })` (the same cache the panel uses; one request per hovered person, never per group) and adds a **Groups** fact with `GroupChips max={3} moreHref={personHref(email)}`; loading is `StateView state="loading"`, a failure the shared error with Try again.
- [ ] **Step 4: Run** `VITEST src/features/people`, `TSC`, `OXFMT` on the touched files — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): group chips on the panel, profile and hover card`.

### Task 6: The Group view on the org chart

**Files:**
- Create: `web/src/features/people/GroupLensPicker.tsx`
- Modify: `web/src/features/people/peopleView.ts`, `orgChartNodes.tsx` (`ChartLens`, `lensOn`, `LENS_NOUNS`), `viewHelp.ts` (`VIEW_HELP.access_group`), `api.ts` (`LinesQuery.accessGroup`, `linesPath`), `useReportingLines.ts`, `ReportingTree.tsx`, `usePeopleChartPage.tsx`, `usePeopleListPage.tsx` (the search `view` drops `access_group` as it drops `needs_fixing`)
- Test: `web/src/features/people/peopleView.test.tsx`, `orgChartNodes.test.tsx`, `ReportingTree.test.tsx`

**Interfaces:**
- Consumes: Task 3 wire params; Task 5 `peopleApi.groups`, `peopleApi.group`, `groupKey`.
- Produces in `peopleView.ts`: `PEOPLE_GROUPS` gains `'access_group'`; `PeopleSearch.access_group?: string`; `parsePeopleSearch` keeps `access_group` and sets `group: 'access_group'` when it comes alone; `peopleHref` drops `access_group` unless the group is `access_group`, and on the List drops both; `isLegacyPeopleSearch` is true for `access_group` without `group=access_group` and for `view=list&group=access_group`; `chartGroupHref(id: string): string`.
- Produces: `ChartLens.accessGroup?: string`; `lensOn` is false for `group: 'access_group'` without `accessGroup`; `LENS_NOUNS.access_group = ['member', 'members']`; `LinesQuery.accessGroup?: string` → `access_group`; `useReportingLines({ …, accessGroup })` sends `highlight` only when the lens is on; `ReportingTree` prop `accessGroup?: string`; `GroupLensPicker({ value, onChange }: { value?: string; onChange: (id: string | undefined) => void })` — without a value a `Button variant="invisible" size="small"` **Choose a group…**, with one an `OrgChartChip` "Group: <label>" (label from `peopleApi.group(id, { limit: 1 })`) with clear "Clear the group"; both open a `ResourcePicker single` of one kind `{ key: 'group', label: 'Groups', glyph: 'group' }` whose paged `search(term, offset)` calls `peopleApi.groups({ q: term, limit: 25, cursor })`, keeping each page's `next_cursor` to answer the next offset.

- [ ] **Step 1: Write the failing tests.** `peopleView.test.tsx`: `parsePeopleSearch({ access_group: 'g1' })` → `{ group: 'access_group', access_group: 'g1' }`; `peopleHref({ group: 'access_group', access_group: 'g1' }, 'list')` has neither param; `peopleHref({ group: 'leads', access_group: 'g1' }, 'chart')` has no `access_group`; `isLegacyPeopleSearch({ view: 'chart', access_group: 'g1' })` is true. `orgChartNodes.test.tsx`: `lensOn({ group: 'access_group' })` false, with `accessGroup: 'g1'` true, `lensNoun` → `['member', 'members']`. `ReportingTree.test.tsx`: the chart's views include **Group**; with `accessGroup` the request carries `highlight=access_group&access_group=g1` and the summary reads "2 members in the company"; without it no `highlight` is sent and the summary reads "Pick a group to light up its members."; a 404 `people_group_not_found` reads "That group is not shown in People any more. Choose another group." (Review Focus 5's web side: the count shown is `highlight_total`).
- [ ] **Step 2: Run them and see them fail.** Run `VITEST src/features/people` — Expected: FAIL.
- [ ] **Step 3: Implement.** `VIEW_HELP.access_group`: hint "The members of one group", shows "Lights up the members of the group you pick. " + `OPENS`, list "The members of one group, on the org chart." Chart views add `{ id: 'access_group', label: 'Group' }` after Agents; the picker sits in the controls' filter slot beside the Unit filter while the Group view is on; switching group or view reopens the default line as the other lenses do.
- [ ] **Step 4: Run** `VITEST src/features/people src/routes/people`, `TSC`, `OXFMT` on the touched files — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): Group view on the org chart`.

### Task 7: The Groups pages

**Files:**
- Create: `web/src/features/people/useGroupsPage.tsx`, `web/src/features/people/useGroupPage.tsx`, `web/src/routes/people/groups/index.tsx`, `web/src/routes/people/groups/$id.tsx`, `web/src/routes/people/groups/groups.test.tsx`, `web/pages/people.groups.json`, `web/pages/people.groups.{id}.json`
- Modify: `web/src/features/people/usePeopleChartPage.tsx` and `usePeopleListPage.tsx` (header `menu`)

**Interfaces:**
- Consumes: Task 5 types, `groupHref`, `GROUPS_PATH`, `GROUP_ORIGIN_LABELS`, `peopleApi.groups`, `peopleApi.group`, `groupsKey`, `groupKey`; Task 6 `chartGroupHref`.
- Produces: `useGroupsPage({ q, onSearch }: { q: string; onSearch: (q: string) => void })` and `useGroupPage({ id, q, onSearch }: { id: string; q: string; onSearch: (q: string) => void })`, each returning `IndexPageBase & IndexPageSingle<…>` with a server `search` and `query.more` from `useInfiniteQuery`.
- Routes: `createFileRoute('/people/groups/')` and `createFileRoute('/people/groups/$id')`, `validateSearch` keeps `q` (list state in the URL), each rendering one `<IndexPage … />`. Route records copy `people.{id}.json` without `entity`: titles "Groups" and "Group", `guard: "people"`, `"gate": {}`.

- [ ] **Step 1: Write the failing tests** in `groups.test.tsx` (router + stubbed `fetch`, as `web/src/routes/people/index.test.tsx`):
  - `lists the groups with their source and size`: `/people/groups` with an Okta row of 3 → "Sales EMEA", "Okta", "3 people", a link to `/people/groups/g1`; typing in the search sets `?q=` and the next request carries `q`.
  - `shows a group's members and the way to the chart`: `/people/groups/g1` → heading "Finance", "Unlisted" when `unlisted` is true, a member row linking to `/people/analyst%40test.com` with "Not in the directory" for a member without a row, and **Show on the org chart** linking to `chartGroupHref('g1')` (`/people?view=chart&group=access_group&access_group=g1`) (compare `URLSearchParams`); with `members.has_more` the load-more control requests `cursor`.
  - `says plainly when the group is not shown`: a 404 `people_group_not_found` → "This group is not shown in People." with a link **All groups** and no Try again.
- [ ] **Step 2: Run them and see them fail.** Run `TSR` then `VITEST src/routes/people/groups` — Expected: FAIL.
- [ ] **Step 3: Implement.** List page: title **Groups**, subtitle "Who is in which access group. Admins manage groups; this page only shows them.", columns Group (`ResourceName`: label, href, description as meta, `Unlisted` badge), Source (origin label), People (`pluralize(n, 'person', 'people')`), empty "No groups to show yet.", nothing found "No group matches." Group page: title the label (`Group` while loading), `back: { href: GROUPS_PATH, label: 'Groups' }`, subtitle the description, badges origin and Unlisted, `count` `member_count`, `secondaryAction` **Show on the org chart**, columns Person (`PersonFace`, name or email, `personHref`, meta title and `personStatusLabel`) and Unit (`unitLabel(unit_path) || unit || 'Not in the directory'`), empty "Nobody in this group is shown in People.", `messages.failed` for a 404 as above and `refetch` only for other errors. People header (chart and List): `menu: [{ label: 'Groups', href: GROUPS_PATH }]`.
- [ ] **Step 4: Run** `TSR`, `VITEST src/routes/people src/patterns/archetype-guard.test.ts src/patterns/views-tabs-guard.test.ts src/patterns/header-actions-guard.test.ts`, `TSC`, `OXFMT` on the touched files; `PYTEST tests/test_spa_shell.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): Groups list and group page`.

### Task 8: Docs, glossary, decision, C4, changelog

**Files:**
- Modify: `app/user_docs/people.md`, `docs/CONFIGURATION.md`, `GLOSSARY.md` (People section), `.claude/rules/frontend-decisions.md` (D86), `docs/c4/l3/api/components.dsl` (`apiPeople`), `docs/c4/l3/spa/components.dsl` (`spaPeople`), `docs/c4/l3/cli/components.dsl` (`cliKnowledge`), `docs/c4/l3/api/relationships.dsl` (`apiMcp -> apiPeople`), generated `docs/c4/MODEL.md` and `docs/c4/DIAGRAMS.md`
- Create: `changelog.d/teag-1705-people-groups.md`

- [ ] **Step 1: User doc.** A `## Groups` section after "The person panel": what the Groups row shows on the panel, profile and hover card (three and +N), the group page and the Groups list (from ⋯ → Groups), the Group view on the chart, who sees what (Everyone never; service-account groups never; the Super admin group and, in super admin mode, groups that guard internal data only for super admins; unlisted groups only for admins with admin rights active, marked Unlisted), members leaving out people of `people.hidden_groups` and deactivated accounts, and that it grants nothing. Add `agnes directory groups`, `agnes directory group "Finance"`, `agnes directory reporting-lines --access-group ID` and the MCP `directory_groups`, `directory_group` to "From the command line and MCP". In the settings list, put **Groups not shown in People** (`people.unlisted_groups`) right after `people.hidden_groups` with one sentence on the difference: one hides a group, the other hides its members.
- [ ] **Step 2: CONFIGURATION, glossary, D86.** A `people.unlisted_groups` row next to `people.hidden_groups` (reader `src/people/groups.py`). GLOSSARY: **Unlisted group** (a Group an admin keeps out of People with `people.unlisted_groups`; nobody sees it there, its members included; admins with admin rights active see it marked Unlisted; its members stay listed; _Avoid_: hidden group, private group, secret group) and **Group page** (People's page of one Group: its name, where it comes from and its members as People rows; it grants nothing and the Group is managed under Admin → Access; _Avoid_: team page, unit page). D85 "Where do groups show in People?": chips (`ResourceChip kind="group"`) on the panel, the profile and the hover card (three and +N); a group page and a Groups list as `IndexPage`s reached from the chips and the People ⋯ menu, not a third tab (D83 stays two tabs); on the chart a **Group** view with a picker (`?group=access_group&access_group=`), not on the List.
- [ ] **Step 3: C4 and changelog.** Add the groups surfaces to the four C4 descriptions, then run `PYTHONPATH=$PWD $V/bin/python scripts/c4.py generate`. Fragment:

  ```markdown
  ### Added
  - **People shows groups.** A person's panel, profile and hover card list the access groups they are in, each opening a group page with its members, and the org chart has a Group view that lights up one group's members. Everyone signed in sees the groups; Everyone, service-account groups and, in super admin mode, groups that guard internal data stay out, and an admin can keep groups out of People with `people.unlisted_groups` in Instance settings. Also `agnes directory groups`, `agnes directory group` and the MCP tools `directory_groups` and `directory_group`. Behind the `people` switch. See [People](/documentation/people).
  ```
- [ ] **Step 4: Run** `PYTEST tests/test_changelog_integrity.py tests/test_user_docs.py` and `SYNCMAP` — Expected: PASS, no errors.
- [ ] **Step 5: Commit** — `docs(people): groups in People`.

### Task 9: Verify in the running app

- [ ] **Step 1:** Run the app locally with the `verify-agnes-app` skill, `people` on, Postgres app-state, and seed groups like `_groups_world` plus one Okta-style group. As an analyst and as an admin with admin rights active check: the Groups row on a panel, a profile and a hover card (three and +N, chips open the group page); the Groups list from ⋯ and its search; a group page's members, paging and **Show on the org chart**; the Group view and picker, counts and Show where; an unlisted group (admin: marked Unlisted; analyst: absent and its URL shows the not-shown message); `people.unlisted_groups` edited as chips in Instance settings taking effect without a restart; a 375px window.
- [ ] **Step 2:** `RUFF` on every touched Python file, `SYNCMAP`, in `web/` `TSC`, `VITEST src/features/people src/routes/people src/patterns`, `OXFMT` on the touched web files — all clean.
- [ ] **Step 3:** Push and open a draft PR on base `zdeneksrotyr-teag-1705-w10-roles-changes` titled "People: groups on cards, group pages and a Group view on the org chart (TEAG-1705 W12)" only when Zdeněk asks; watch CI; never ready, auto-merge or merge.
