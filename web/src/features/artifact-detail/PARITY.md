# /artifacts/{artifact_id} feature parity: Jinja → React

This checklist is the source of truth for flipping the Artifact detail page `/artifacts/{artifact_id}` to React. It
applies decision D10 (`.claude/rules/frontend-decisions.md`: a migration drops no control the Jinja page has). Each row
names a user-visible control, state, message or behaviour, where the Jinja head implements it (`artifact_detail.html`
element id, an include, or a function in one of its scripts under `app/web/static/`) and the API it calls (method +
path). Tick `[x]` when the React head covers the row; tick a deliberate difference too and add "(decided: …)".

The port lands staged (`spa: false`) in four slices, one PR each (Václav, 2026-10-29): 1 route, page context, header and ⋯ menu, Who sees what, My labels, Summary and tags, Version history; 2 People & access, Comments, Decisions; 3 Knowledge map and links, Links to share, Lifecycle, For readers, Cover, Ask settings; 4 Data, viewer-authors, Access requests, Access analytics, Webhooks / Watch, Transfer ownership. The paper-theme rail and ⋯ placement fold into one React layout, and times use D28 `Timestamp` rather than D59.

Sources read: `app/web/router.py` `artifact_detail_page` and helpers (`_artifact_backing_accounts`,
`_mark_unreadable_tables`, `_artifact_unoffered_service_accounts`, `_any_remote_table_registered`,
`_artifact_shared_with`, `_head_content_system`, `_head_design_system`, `_summary_ai_available`,
`_reader_menu_items_context`, `_chat_questions_limits`, `_artifact_list_return`), `app/artifacts/edit_entry.py`,
`app/artifacts/reach_summary.py`, `app/artifacts/access.py`; `app/web/templates/artifact_detail.html` and its includes
`_artifact_reach.html`, `_artifact_watch_form.html`, `_aw_auth_header_fields.html`, `_webhook_guide.html`,
`macros/_detail.html`; scripts `js/artifacts.js` (`detailPage` IIFE only), `js/artifact_watch.js` (`guide`,
`channelForm`, `ownerPanel`, `watchPanel`, `webhookTestUrl`), `js/artifact_links.js`, `js/artifact_connections.js`,
`js/artifact_copy_menu.js`, `js/artifact_context.js`, `js/artifact_decisions.js`, `js/detail_sections.js`,
`artifacts/when.js`; `.claude/rules/artifacts.md`, `docs/artifacts.md#invariants`.

**Access legend** (who sees the row). Levels come from `effective_level` (`app/artifacts/access.py`,
`LEVEL_ORDER = read < contribute < manage < owner < admin`):

- `read` = Reader, `contribute` = Commenter, `manage` = Editor, `owner` = the artifact's owner,
  `page-admin` = `is_user_admin(viewer)` (instance Admin; resolves to artifact level `admin`).
- Template shorthands: `can_manage` = manage/owner/admin, `can_owner` = owner/admin. "manage+" = manage, owner,
  page-admin; "owner+" = owner, page-admin; "all" = every level.
- Flags: `trashed` (status `trashed`; only owner and page-admin can open the page at all), `final`,
  `paper` (`detail.redesign`, instance theme `paper`), `public-off` (`artifacts.external_access == 'deny'`),
  `chat-switch` (`artifact_chat_enabled()`), `web-editor` (switch `artifact_web_editor`), `apps-merged`
  (`artifacts_apps_merged_enabled()`), `look-next` (`look_next()`), `no-host` (`pub.url` empty: no artifacts/reader
  host configured), `personal-agent` (`_personal_agent_available`).

## Route, server handler, redirects, 404

- [x] `GET /artifacts/{artifact_id}` served by `artifact_detail_page` (signed-in user via `get_current_user`) — all
- [x] Artifacts off (`artifacts_config().enabled` false) → 302 redirect to `/` — `artifact_detail_page` — all (React: the `artifacts` guard)
- [x] Caller cannot see the artifact (no row, no level, or trashed and not owner/admin) → 404 `artifact_not_found`, never 403 (existence non-leak) — `_require_read` = `require_artifact_level("read")` — all (React: entity `artifact`, and the API's own 404)
- [x] Page `level` resolved once through the same dependency the REST API uses, so page and API never disagree — `_require_read` — all (React: `GET /api/artifacts/{id}/page-context` uses `_require_read`)
- [x] Browser title "{title} — Artifacts — {INSTANCE_NAME}" — `block title` — all (React: `document.title` set from the loaded title)
- [x] `<body class="detail-page">` — `block body_attrs` — all (n/a: the SPA shell owns `<body>`)
- [x] `?return=` back target: `/artifacts-filters…` rewritten to `/artifacts…`; only `/artifacts` or `/artifacts?…` without `\` or `//` accepted, else `/artifacts` — `_artifact_list_return` → `list_href` — all (React: `listHref`)
- [x] `?edit=1&page=<id>` on load: the same, resolved against that Page's edit entry (`GET page-context?page_id=`) and opening `openEditor(artifactId, pageId)`; the reader menu on a Page's latest revision links here.
- [x] `?edit=1` on load: strips `edit` from the URL (`history.replaceState`), then opens the editor (button), follows the Agnes link (anchor), or toasts "This page cannot be edited from here right now. It may be final, or editing may not be available to you." — `artifacts.js` `detailPage` (`editParams`) → `POST /api/artifacts/working-copies` — manage+ (toast for anyone else)
- [x] `#lifecycle` hash opens the Lifecycle panel and focuses `#pd-expires` — `detail_sections.js` `openHashTarget` + `artifacts.js` (`expiresInput.focus()`) — manage+, not trashed (React: `useFocusOnHash` focuses the Valid until date, or the first lifecycle field while a draft has none; audit row U7)
- [x] `#pd-access` hash opens People & access and focuses the group picker after 350 ms — `accessPanel` `focusAccessPicker` — all (focus only owner+) (decided: option A, People & access is a summary plus ShareDialog; `#pd-access` opens the section, there is no inline picker to focus)
- [x] `#pd-tags` hash focuses the label input after 350 ms (also on `hashchange`) — `artifacts.js` tags block — all, not trashed (React: `useFocusOnHash` focuses `TagsEditor`'s Add tag, its way in to a new label; audit row U7)
- [x] `#access-requests` hash scrolls to the Access requests section once it has rows — inline script `syncVisibility` — owner+, not trashed (React: `DetailPage` scrolls to `#access-requests` once the section renders)
- [x] Any in-page `a[href^="#"]` into a collapsed section expands it first; `hashchange` does too — `detail_sections.js` capture-phase click + `openHashTarget` — all (React: `DetailPage` opens the hash target on load and on `hashchange`)
- [x] Manager-only fields (chat pin id/name, reminder agent) never reach a non-manager's context — `_drop_manager_only(decorated)` — read, contribute (React: `GET /api/artifacts/{id}` already drops them)
- [x] Stylesheets loaded: `css/drawer.css`, `css/artifact_watch.css`, `css/artifact_context.css`, `css/artifact_decisions.css`, detail styles, `css/filter_toolbar.css` + large inline `<style>` (`.pd-*`) — `block head_extra` — all (n/a: D17, the React head adds no page stylesheet)

## Header, sticky bar, meta line and ⋯ menu

- [x] Breadcrumb "Artifacts" back link to `list_href` (or `/artifacts`) — `detail.hero(crumbs=…)` — all
- [x] Kind tile/glyph: `page`/`page` with type label "Page" when `look-next` or `apps-merged`, else `file`/`doc` "Artifact" — `_as_page` — all (type label shown on `paper` only) (decided: one layout for every theme; the header always shows the `page` tile, no type label)
- [x] Title `pub.title` in `.detail-hero h1` — `detail.hero(name=…)` — all
- [x] Fixed description "A self-contained document at a stable link, with numbered versions and comments." — `detail.hero(description=…)` — all
- [x] Owner line "Owned by **{owner_label}**" (owner name, else email, else user id) — `detail.hero(owner_name=…)` — all
- [x] Head keywords as tags under the header; link to `/artifacts?topic=<json-escaped>` only when `web-editor` (`tags_link_to_list`), else plain — `detail.hero(tags=head_keywords, tag_href=…)` — all (React: `PageHeader` `tags`, `TagChip`s linking to `topicHref` when `tags_link_to_list`; audit row U7)
- [x] Meta item (key icon) reach label: "Public link" / "Everyone signed in" / "Only the shared groups" ("Only the shared groups" when `public-off` and visibility public) — `_meta`, `_reach_label` — all (decided: the meta items join the subtitle line; the reach words are D46's Public link / Everyone / Groups)
- [x] Meta item (history icon) "Current version v{n}" when a head exists — `_meta` — all
- [x] Meta item (chat icon) "{n} open comment(s)" when `threads_open` > 0 — `_meta` from `svc.list_comments` counts — all
- [x] Primary "Open ↗" to `pub.url`, new tab — `#pd-open` — all, not `no-host`
- [x] Split "Copy link" copies `pub.url`, toast "Link copied" / "Could not copy — select and copy manually" — `#pd-copy-link` `.pd-copy`, `artifacts.js` copy handler — all, not `no-host` (decided: Copy link is the header's secondary action when no Edit is offered; otherwise it is in ⋯)
- [x] Caret menu "More links to copy": "Copy reader link", "Copy review link", "Copy presentation link" (`url#present`), "Copy raw link"; Arrow/Home/End/Escape/Tab keyboard, closes on outside click, scroll, resize — `#pd-copy-caret`, `#pd-copy-menu`, `artifact_copy_menu.js` `init` — all, not `no-host` (decided: the four copy items live in the ⋯ menu)
- [x] "Ask {brand}" (brand = `instance_brand_short` or "Agnes") to `ask_page_path(share_id)`, same tab — `#pd-ask` — all when `chat-switch` AND `pub.chat_enabled` AND `user_may_start_chat` (decided: in the ⋯ menu, D22 allows one secondary action)
- [x] "Restore from trash" primary button, confirm "Restore this Artifact?" / "It becomes reachable at its link again." → toast "Restored", reload — `#pd-restore` `[data-pd-restore]` → `POST /api/artifacts/{id}/restore` — manage+ and `trashed` (in practice owner+, since only they can open a trashed artifact)
- [x] "Edit" button opens a working copy then navigates to `/artifacts/edit/{copy.id}`; label "Opening…" while busy; errors via alert "Could not open the editor" / "Could not open the editor. Check your connection and try again." — `#pd-edit` (button) `openEditor` → `POST /api/artifacts/working-copies` — manage+, `web-editor`, not trashed, not final, `edit_route` = `editor`
- [x] "Edit with {brand}" link to `agnes_url` (ask page when chat on for the artifact, else `/chat?q=<edit prompt>`), tooltip "This page is edited with {brand}[ because {reason}]." — `#pd-edit` (anchor) `web_editor.route == 'agnes'` — manage+, `web-editor`, not trashed, not final, route `agnes`, `user_may_start_chat`
- [x] Disabled "Reopen as draft to edit" on a final artifact — `#pd-edit-final` — manage+, `web-editor`, `final`
- [x] "Share" jumps to `#pd-access` and focuses the group picker — `a[data-access-jump]` — owner+, not trashed (todo: lands in slice 2 with People & access) (React: "Share…" in the ⋯ menu jumps to `#pd-access`, where the Share button opens ShareDialog; decided: menu placement folded into one layout)
- [x] ⋯ menu "Rename…": prompt "Rename artifact" (default current title, confirm "Rename"); updates h1, sticky title and `document.title` in place, toast "Renamed"; error alert "Could not rename the artifact" — `#pd-rename` → `PATCH /api/artifacts/{id}` `{title}` — manage+, not trashed, `paper` only (decided: on every theme, Václav 2026-10-29)
- [x] ⋯ "Rotate link": confirm "Rotate the link?" / "The old link stops working immediately — anyone who needs the new one has to be told." / "Rotate" → toast "Link rotated", reload — `#pd-rotate-link` → `POST /api/artifacts/{id}/rotate-link` — owner+, `pub.url` set, `paper` only (decided: on every theme)
- [x] ⋯ "Set password" (public, no password) / "Change password" (public, has password): prompt "Set a password" / "Readers must enter this to open the link. Use at least 8 characters." (password input, "Save") → toast "Password set", reload; error alert "Could not set the password" — `#pd-set-password` → `PUT /api/artifacts/{id}/password` `{password}` — owner+, `pub.url` set, visibility public, `paper` only (decided: on every theme)
- [x] ⋯ "Clear password" (whenever a password is stored, even if inert): confirm "Clear the password?" / "The link becomes readable without one." → toast "Password cleared" — `#pd-clear-password` → `DELETE /api/artifacts/{id}/password` — owner+, `pub.url` set, `has_password`, `paper` only (decided: on every theme)
- [x] ⋯ separator, then danger "Move to trash": confirm "Move to trash?" / "It stops being reachable at its link until restored." → toast "Moved to trash", reload — `#pd-trash` → `DELETE /api/artifacts/{id}` — manage+, not trashed, `paper` only (decided: on every theme)
- [x] ⋯ danger "Purge permanently": confirm "Purge permanently?" / "Every version, blob and comment is deleted. This cannot be undone." → toast "Purged", reload — `#pd-purge` → `DELETE /api/artifacts/{id}/purge` — owner+, `trashed`, `paper` only (decided: on every theme; after a purge the page goes to /artifacts)
- [x] ⋯ menu is rendered only on `paper` (`{% if redesign and menu %}` in `macros/_detail.html`): on other themes Rename/Rotate/Password/Trash/Purge are not reachable from this page (decide whether React shows them on every theme) — `_menu_items`, `detail.menu` — n/a (decided: one React layout for every theme, Václav 2026-10-29)
- [x] Confirmed actions share one flow: `confirmModal` → request → non-OK shows `errorMessage` (detail.message/error + " (hint)", else "{fallback} (HTTP n)") in `alertModal`, fallback "That did not work"; network error "Request failed: …" — `withConfirmedAction`, `errorMessage` — manage+ (React: `ConfirmAction` with the error in the dialog; success refreshes the queries instead of reloading)
- [x] Sticky title bar appears (and becomes focusable, `inert` removed) once the hero title row scrolls out of view: title, "Open ↗", split Copy link + caret menu (split hidden ≤640px), "Ask {brand}", "Restore from trash", "Share" — `#pd-stickybar`, `stickyBar` (IntersectionObserver on `.detail-hero__title-row`) — all (each button under its header row's gate) (decided: the sticky bar folds into the one React layout; the header actions stay reachable at the top)

## Page body scaffold

- [x] Root carries `data-pub-id`, `data-pub-title`, `data-pub-level`, `data-reader-url`, `data-head-version` — `.artifact-detail-page` — all (n/a: the data attributes fed the Jinja scripts; React reads the same values from its queries)
- [x] Two-column layout with right rail on `paper` (`detail.cols_open`/`aside_open`), single column otherwise — `macros/_detail.html` — all (decided: one layout, Václav 2026-10-29)
- [x] "Expand all" / "Collapse all" open or fold every collapsible section and store each choice — `.pd-sections-bar` `[data-sections-all]`, `detail_sections.js` `setAll` — all (React: `DetailPage` `sectionsBar`)
- [x] Every section title row is a toggle (`aria-expanded`), choice remembered per viewer in localStorage `agnes.section.<collapse key>` (not per artifact), stored choice beats server default; mouse click blurs the button — `detail.section_open(collapse=…)`, `initSections` — all (React: `DetailPage` `rememberSections` keeps it in `agnes.section.<collapse key>` as `open`/`closed`, the same keys and values, so choices made on the Jinja page carry over; audit row U7)
- [x] Section status text slot updated live by scripts — `AgnesDetailSections.setStatus` — all (React: section metas derive from the loaded queries: comments, opens, webhooks, Watching)
- [x] "Show more" pager: first 10 rows, "Showing X of N · Show 10 more · Show all (N)", detail rows (`data-pager-skip`) never counted — `detail.more_pager`, `AgnesDetailSections.paginate` — all (React: `LongList` / `IndexBody` "Show all" footers)
- [x] Section order (main column): Who sees what (non-`paper` only), My labels, People & access, Summary and tags, Version history, Decisions, Comments, Knowledge map, Links to share, Lifecycle, For readers, Ask {brand}, Data, Access requests, Access analytics, Webhooks / Watch this artifact, Transfer ownership; rail on `paper`: Who sees what, facts, Owner, Sharing — `artifact_detail.html` — n/a (decided: one React layout; People & access leads, Who sees what is the aside)

## Who sees what (reach card)

- [x] Rendered as the first rail block on `paper` (`reach_variant='side'`), else as a collapsible main-column section (collapse key `artifact-reach`, status = who text) — `_artifact_reach.html`, `#pd-reach` — all (decided: one layout; a collapsible section)
- [x] "Who can open it": headline (e.g. "Only you", "Only {owner}", "Everyone signed in to {instance}", public link wording) + detail ("You own it" / "{owner} owns it"; "; {names} can manage"; "{n} people shared directly") — `#pd-reach-who`, `reach_summary_for` → `reach.who` — all
- [x] "Change sharing" link to `#pd-access` (focuses picker) — `.pd-reach__link[data-access-jump]` — owner+, not trashed (todo: lands in slice 2 with People & access) (React: `ReachCard` "Change sharing" → `#pd-access`, owner+, not trashed)
- [x] "Live data": sentence such as "Same numbers for everyone, fetched as the technical account {name}." + " That account may serve: {groups}." — `#pd-reach-data`, `reach.data.text` — all
- [x] Technical account name in that sentence is a link to `/admin/users/{account_id}` (new tab) — `[data-reach-account]` — page-admin (React: a link under the sentence)
- [x] "Change data" link to `#pd-data` — `.pd-reach__link` — manage+, not trashed (todo: lands in slice 4 with Data) (React: `ReachCard` "Change data" → `#pd-data`, manage+, not trashed, when the Data section exists)
- [x] "Check" rows, one per check, toned ok/warn/danger (`role=status` unless ok): e.g. "No technical account is chosen — nobody sees the numbers until one is.", account may no longer back artifacts, account may not serve the owner, "{names} can open this artifact but the account may not serve {names} — …", "OK — nothing to check: no live data." — `[data-reach-check]`, `reach.checks` — all (React: warn/danger checks as one `Note` list, ok checks as text)
- [x] Password badge "Password-protected — you skip it as owner/manager; others must enter it." — `#pd-reach-password-badge`, `reach.password_badge` — all (when applicable)
- [x] Inert password note (password stored but not a public link) — `#pd-reach-password-inert`, `reach.password_inert_note` — all (when applicable)

## My labels (private tags)

- [x] Section "My labels" (collapse `artifact-tags`), status "{n} label(s)" or "not available" — `#pd-tags` — all
- [x] Unavailable states: "Labels can't be changed while it is in the trash." (trashed) / "Labels aren't available for this account." (`my_tags` is None: repo error or principal without a person) — `#pd-tags .pd-note` — all
- [x] Note "Only you see your labels. Tags, set in the Summary and tags section, are public." — all, not trashed
- [x] Label chips linking to `/artifacts?tags=<escaped>` with × "Remove label {t}" — `#pd-tags-list`, `[data-pd-tag-remove]` → `PUT /api/artifacts/{id}/tags` `{remove:[t]}` — all, not trashed (React: `TagsEditor`)
- [x] "Add a label" input (placeholder "Type a label and press Enter"), Enter adds a normalised (collapsed whitespace, trimmed, lower-cased) label; duplicate silently clears; invalid → "A tag is 1 to 40 characters." — `#pd-tags-input`, `changeTags` → `PUT /api/artifacts/{id}/tags` `{add:[t]}` — all, not trashed (React: `TagsEditor`)
- [x] Autocomplete datalist of the caller's existing labels minus ones already on — `#pd-tags-options` ← `GET /api/artifacts/tags` — all, not trashed (React: `TagsEditor` picker fed by `GET /api/artifacts/tags`)
- [x] Writes serialized through one queue; response re-renders chips and status; error "Could not save your tags" in `#pd-tags-err`; screen-reader announcements "Added tag …" / "Removed tag …" in `#pd-tags-live`; focus returns to input after remove — `tagQueue`, `renderTags` — all, not trashed (React: `TagsEditor` re-renders from the saved response; a failed save toasts "Could not save your tags")

## People & access

- [x] Section "People & access" (collapse `artifact-access`), status "{reach label} · {n} group(s)" — `#pd-access` — all (TEAG-1147: React adds "· {n} people shared directly", the Who sees what wording, and drops "0 groups" when only people hold it; the section lists the people by name to the owner or an admin, a count to everyone else)
- [x] Panel modes: groups/people/link editable only by owner+ on a live artifact (`data-edit-groups`); comment rules editable by manage+ on a live artifact (`data-edit-rules`); everyone else reads — `#pd-access-panel` — all (decided, Václav 2026-10-29: owners edit in the shared Share dialog; a manager who is not the owner edits the comment rules in place)

### Groups with access

- [x] Heading "Groups with access", line "Owner: **{owner_label}** — full control." — `.pd-access__owner` — all
- [x] Table Group / Members / Role (/ actions); Everyone row first with sub-label "everyone signed in", then alphabetical — `#pd-access-groups`, `_artifact_shared_with` — all (React: a read-only list in the section; editing is in the Share dialog)
- [x] Members count per group (`—` when unknown; column hidden ≤480px) — `user_group_members_repo().count_members` — all
- [x] Role as badge (Reader / Commenter / Editor; info tone when not Reader) for read-only viewers and for the Everyone row — `.badge` — all
- [x] Role select Reader/Commenter/Editor per group, marks dirty — `select[data-access-level]` — owner+, not trashed (React: in the Share dialog)
- [x] "Remove" per row — `[data-access-remove]` — owner+, not trashed (React: in the Share dialog)
- [x] Foreign group (outside the caller's shareable set, not Everyone): role select disabled, note "Shared by an admin or a previous owner — you can remove it; only an admin can change its role."; Remove still works and is sent as `remove_group_ids` — `data-foreign` (server-computed via `shareable_group_ids`), `lockForeignRows` — owner+ (page-admin's shareable set differs) (React: the Share dialog keeps groups the owner cannot pick as locked rows)
- [x] Empty row "Not shared with any group yet." — `#pd-access-empty` — all
- [x] Role legend: "**Reader** — reads." / "**Commenter** — reads and comments." / "**Editor** — publishes new versions and changes settings." — `.pd-access__levels` — all
- [x] Add-group search with datalist of shareable groups (minus Everyone and present ones), "Add group" button or Enter; exact name match, else a unique partial match; error "No group you can share with matches “{typed}”. Pick one from the list." — `#pd-access-add-input`, `#pd-access-add`, `addGroup`, `findTarget` ← `GET /api/sharing/groups` — owner+, not trashed (React: the Share dialog's group search)
- [x] New row italic with "added — not saved yet, click Save access", Members "—", role Reader — `newRow` — owner+ (React: the Share dialog marks pending changes and summarises them above Save)
- [x] Note "You can add the groups you belong to. A new group starts as Reader." — owner+, not trashed (React: the Share dialog's note)

### People with access (direct grants)

- [x] Heading "People with access"; table Person / Role / actions; name with email sub-line (text set via `textContent`) — `#pd-people-table`, `#pd-people-list` ← server `shared_users` (`user_grants_for`) — owner+, not trashed
- [x] Role select per person and "Remove" — `[data-people-level]`, `[data-people-remove]` — owner+, not trashed
- [x] Empty "Not shared with any person directly yet." — `#pd-people-empty` — owner+, not trashed
- [x] Person search (≥2 chars, 250 ms debounce, out-of-order responses dropped), datalist "Name <email>"; 429 → "Too many searches, try again in a minute." — `#pd-people-add-input` → `GET /api/artifacts/people?q=…&limit=10` — owner+, not trashed (React: design-system Combobox; each term is one cached query, so late answers cannot overwrite newer ones)
- [x] "Add person" / Enter: exact label or email match; already listed → "{email} already has access to this artifact."; no match → "No person matches “{typed}”. Type at least 2 characters and pick one from the list." — `#pd-people-add`, `addPerson`, `#pd-people-err` — owner+, not trashed
- [x] New person row "… — added, not saved yet, click Save access" — `newPersonRow` — owner+ (TEAG-1147: React keeps people in the Share dialog's draft; adds, role changes and removals show in the dialog's change summary and save with its Save, in the same request as the groups)
- [x] Note "A person added here gets Reader access; change the role before saving." — owner+, not trashed (decided 2026-11-13: dropped from Share, the role picker on each added row already says Reader)

### Who can open the link

- [x] Heading "Who can open the link" — all (decided 2026-11-13: in Share it reads "General access", one select plus the chosen option's one-line description)
- [x] Choice cards (radiogroup; whole card clickable): "Public link" — "Anyone with the link can open it, signed in or not." (absent when `public-off`); "Everyone signed in" — "Everyone signed in to {instance} can open it."; "Only the people and groups above" — "Only you and the people and groups listed above." — `#pd-access-reach`, `[data-reach-card]` — owner+, not trashed (decided, D46: the choices are titled with the shared vocabulary, "Public link" / "Everyone" / "Only people with access"; 2026-11-13: one select, only the chosen option's description shows, password and end date appear under it for Public link and Everyone)
- [x] Read-only: chosen title + description — `.pd-access__value` — read, contribute, manage (and anyone on a trashed artifact)
- [x] Password block shown only while "Public link" is picked: checkbox "Require a password to open the link" (hint "Anyone opening the public link enters it first; you and Editors skip it."), password input (placeholder "Password is set; type a new one to change it" / "Enter at least 8 characters") shown while ticked, focused on tick — `#pd-access-password`, `#pd-access-password-on`, `#pd-access-password-input` — owner+, not trashed, not `public-off`
- [x] Public link turned off but artifact is public: "Public link turned off on this instance — only signed-in people it is shared with can open it." + " Pick another option to change who can open it." for editors of groups — `#pd-access-public-off` — all, `public-off`

### How others can contribute / Comments rules

- [x] Heading "Collaboration settings" with "**Passage comments** — people on the page select text and comment on it." and "**Document comments** — a whole Markdown reply from a person or their assistant, often a complete suggested text. The author folds comments into a new version and marks them addressed." — `.pd-contrib` — all (decided 2026-11-13: comment rules are not in Share any more; they live in Settings › Access › Comments, and Share links there with "Comment settings")
- [x] Checkbox "Anyone who can open it may comment" (hint "Off: only Commenters and Editors may comment.") — `#pd-access-comments-open` — manage+, not trashed
- [x] Checkbox "Comments are visible to everyone who can open it" (hint "Off: each person sees only their own comments; Editors see all.") — `#pd-access-comments-visible` — manage+, not trashed
- [x] Checkbox "The document may ask readers to send answers" (hint "On: the document can offer a send button; the reader confirms every answer, which is stored as a comment.") — `#pd-access-form-responses` — manage+, not trashed
- [x] Read-only versions: "Anyone who can open it may comment" / "Only Commenters and Editors may comment"; "Comments are visible to everyone who can open it." / "Each person sees only their own comments; Editors see all."; "The document may ask readers to send answers." / "The document cannot ask readers to send answers." — `.pd-access__value`, `.pd-note` — read, contribute (and trashed)

### Save access

- [x] "Save access" button + "Unsaved changes." marker shown on any edit — `#pd-access-save`, `#pd-access-dirty`, `markDirty` — manage+, not trashed (decided: each part saves on its own — groups and people with the dialog's Save, link and comment rules with their own buttons)
- [x] Validation: public + password ticked + no new password and none stored → "Enter a password, or untick Require a password."; a new password under 8 characters → "The password needs at least 8 characters." — `saveBtn` handler — owner+
- [x] Save order, each part only when changed: (1) comment rules → `PATCH /api/artifacts/{id}` `{comments_open, comments_visible, form_responses}`; (2) groups and/or people in ONE request → `PUT /api/sharing/artifact/{id}` `{group_ids, levels (non-read only), remove_group_ids?, users:[{email, level}]}`; (3) reach change → `PATCH /api/artifacts/{id}` `{instance_audience: everyone|shared}` when not public, then `PUT /api/artifacts/{id}/visibility` `{visibility: public|instance, password?}` when moving to/from public; (4) password → `PUT /api/artifacts/{id}/password` or `DELETE /api/artifacts/{id}/password` — `accessPanel` save — manage+ (2–4 owner+) (decided: one request per panel, each sent only when that panel changed; groups and people share the dialog's one `PUT`, each part only when it changed)
- [x] All panel controls disabled while saving; label "Saving…"; toast "Access saved" (reload) or "Nothing to save" — `accessPanel` — manage+ (React: each panel disables its own Save while saving; toast "Access saved")
- [x] Partial failure message "Could not save {the comment settings|the groups|the people|the groups and people|who can open the link|the link and its password|the password}: {reason}" + " Already saved: …." — `fail`, `#pd-access-err` — manage+ (React: each panel names what failed — "Could not save who can open the link / the comment settings: …"; the Share dialog says "No Agnes account for {email}." on `unknown_user`)
- [x] Refusal wording: `audience_exceeded` (409) → server message + hint, else "The technical account that fetches this artifact's live data may not serve {names|everyone it reaches}. Remove those grants, ask an admin to widen that account's artifact audience, or switch live data to per-reader (viewer) mode."; `group_not_shareable` → "You can only share with groups you belong to. Remove that group, or ask an admin to share it."; `unknown_user` → "No Agnes account for {email}." — `refusal` — manage+ (React: panels show the server's message; the Share dialog keeps its own refusal wording)

## Summary and tags (head version)

- [x] Section shown only when the head has a summary or keywords, or the viewer may edit (collapse `artifact-summary`, status "v{n}" or "not written yet") — `#pd-summary` — all (conditional)
- [x] Summary text (pre-line) — `#pd-summary-text` — all
- [x] Empty: "No summary for v{n} yet." + " Add one or two sentences so the list and search can describe it." for editors — `.pd-note` — all
- [x] Note "Tags are public: everyone who can open this artifact sees them and can filter the list by them." — `#pd-public-tags-note` — all
- [x] Public tag chips, linked to `/artifacts?topic=…` only when `web-editor`; "No tags yet." when none and not editable — `#pd-public-tags` — all
- [x] "Generated by the assistant from the document." when `summary_source == 'llm'` — `.pd-summary__source` — all
- [x] "Edit summary" / "Add summary" opens the form, hides itself and the empty-state Generate — `#pd-summary-edit` — `can_edit_summary` (manage+ OR the head version's author)
- [x] "Generate with AI" (empty state and inside the form); disabled with tooltip "No server-side model is configured — an admin sets one in the AI config" when no model, else tooltip "Suggest a summary and tags with the server-side model — you review both before saving"; busy "Generating…"; fills summary and tags (opens tags form), keeps `suggestion_token`, toast "Suggestion ready — review it, then save"; error alert "Could not generate a summary" — `#pd-summary-generate-empty`, `#pd-summary-generate`, `generateSummary` → `POST /api/artifacts/{id}/versions/{n}/summary/suggest` — `can_edit_summary`
- [x] Summary form: textarea "Summary" (placeholder "One or two sentences: what this is and who it is for.", max 2000), "Save summary" (sends `summary` or null, `suggestion_token`, and `keywords` when the tags form is open) → toast "Summary saved", reload; error "Could not save the summary"; "Cancel" — `#pd-summary-form`, `#pd-summary-save` → `PATCH /api/artifacts/{id}/versions/{n}/summary` — `can_edit_summary`
- [x] "Edit tags" / "Add tags" opens tags form: field "Tags" (placeholder "teag-292, revenue, q3", hint "Comma-separated, at most 20 of at most 40 characters. Saved without a new version."), "Save tags" → toast "Tags saved", reload; error "Could not save the tags"; "Cancel" — `#pd-public-tags-edit`, `#pd-public-tags-form`, `#pd-public-tags-save` → `PATCH /api/artifacts/{id}/versions/{n}/summary` `{keywords}` — `can_edit_summary`

## Version history

- [x] Section "Version history" (collapse `artifact-versions`), status "{n} · current version v{head}" — `#pd-versions` — all
- [x] Empty "No versions yet." — `detail.empty` — all
- [x] Table # / State / Note / Base / Created / actions, newest first; head row badge "current version"; State badge "live"; note truncated with full text in tooltip, "—" when none; Base "v{n}" or "—"; Created relative time — `#pd-versions-table` — all (React: `IndexBody`; times via D28 `Timestamp`, Václav 2026-10-29)
- [x] Paging: head plus the nine newest others show (ten when no head), rest behind "Show more" — `data-paged-out`, `detail.more_pager('pd-versions-tbody', …)` — all (React: "Show all (N)" instead of pages of ten)
- [x] "Compare with current version" on each non-head row (opens Compare modal with lower/higher of row and head) — `[data-pub-action="compare"]` — all, when a head exists
- [x] Row ⋯ menu (details/summary; panel moved to body, fixed-positioned, one open at a time, Escape/outside click closes, follows scroll/resize) — `details.pd-rowmenu`, `rowMenus` — manage+ (React: `IndexBody` row menu)
- [x] "Make current version" (non-head): confirm "Make v{n} the current version?" / "Readers see this version until you change it again." / "Make current" → toast "v{n} is now the current version", reload — `[data-pub-action="pin"]` → `PUT /api/artifacts/{id}/head` `{mode:"pinned", number}` — manage+
- [x] "Delete" (danger): confirm "Delete v{n}?" / "This cannot be undone." → toast "Deleted v{n}", reload — `[data-pub-action="delete-version"]` → `DELETE /api/artifacts/{id}/versions/{n}` — manage+

### Compare versions modal

- [x] Modal "Compare versions" with Older/Newer version selects (all versions), +/− stats, "Close", backdrop click closes — `#pd-compare-modal`, `comparePanel` — all, when versions and a head exist (React: `DialogShell`)
- [x] Tabs "Side by side" / "Changes" (Changes default on open) — `#pd-compare-tab-side`, `#pd-compare-tab-changes`, `setTab` — all
- [x] Changes: "v{a} → v{b} · comparing the {Markdown source|built HTML}", unified diff with line numbers, tinted +/− rows, gaps folded "⋯ N unchanged line(s)", "No differences.", "Pick two different versions.", "Loading…", errors "Could not compare these versions[: …]"; stale responses dropped — `#pd-compare-kind`, `#pd-compare-diff`, `renderUnified`, `load` → `GET /api/artifacts/{id}/diff/{a}..{b}?fmt=json` — all
- [x] "Data queries (queries.json)" block: unified SQL diff for Editors, else "Added: … · Removed: … · Changed: …" names only, "The data queries did not change.", or "The data queries changed." — `#pd-compare-queries` — all (SQL manage+, decided by API)
- [x] Side by side: two sandboxed iframes (`sandbox="allow-scripts"`, no-referrer) of `{reader url}/v/{n}/embed?c=<code>&vs=<other>`, loaded only while the tab shows, single-use codes minted per load — `#pd-compare-frame-from`, `#pd-compare-frame-to`, `loadFrames` → `POST /api/artifacts/{id}/embed-codes` `{versions}` — all, not `no-host`
- [x] Per-side heading "v{n}" and "Open ↗" to `{reader url}/v/{n}` — `#pd-compare-side-from(-title)`, `#pd-compare-side-to(-title)`, `setSideLinks` — all, not `no-host`
- [x] Gate when the frame has no reader-host session (`agnes-artifact-embed-gate` postMessage from our frame): "Open the artifact once to sign in on the reader host, then reopen this comparison." or for password "This artifact is password-protected. Open it once to unlock it on the reader host, then reopen this comparison." + "Open the artifact ↗" — `#pd-compare-gate`, `showGate` — all, not `no-host`
- [x] "Scroll both versions together" checkbox (default on) relays `agnes-embed-scroll` ratios between frames — `#pd-compare-scroll-sync` — all, not `no-host`
- [x] Note "A read-only preview: live data and the reader menu load only when a version is opened on its own." — `.pd-compare__sidenote` — all, not `no-host`
- [x] No host: "No artifacts host is configured, so the versions cannot be rendered here." — `detail.empty` — all, `no-host`

## Decisions

- [x] Section shown when decisions exist or the viewer may write (collapse `artifact-decisions`, status "{n} recorded" / "none yet") — `#pd-decisions` — all (conditional); `can_write` = `decisions.list_decisions(...).may_manage` and not trashed
- [x] Intro "What was decided about this artifact, by whom and why. Decisions are a record beside the versions: they can be added after it is final, and never change the document." — `.pd-decisions__intro` — all
- [x] Empty "No decisions recorded yet." — `detail.empty` — all
- [x] Decision row (details): title, outcome badge accepted/rejected/deferred (success/danger/warn), "superseded" badge, "v{n}" badge, "{decided_by} · {YYYY-MM-DD}" — `.pd-decision` — all (data from server render, `svc.decisions.list_decisions`) (React: `CollapsibleList`; outcome as a soft `Badge`, D61) (TEAG-1146: a superseded title is muted and struck through, as `.pd-decision.is-superseded` did)
- [x] Expanded: statement and "Rationale" rendered as Markdown (`AgnesIssueMarkdown`), "Superseded by {title|a newer decision}." / "Replaces {title|an earlier decision}." jump links (open + highlight 2 s), "Comments it came from" list (link or label, "on v{n}", "Source comment unavailable"), "Recorded by {name}." — `[data-md]`, `[data-jump-decision]`, `renderMarkdownIn` — all (TEAG-1146: the jumped-to row is highlighted for 2 s, `FLASH_MS`, as `is-focus` did; also from the map's "Show in Decisions")
- [x] "Edit" per row loads the decision and opens the form (keeps only available source ids); error "Could not load the decision" — `[data-decision-action="edit"]` → `GET /api/artifacts/{id}/decisions/{decision_id}` — `can_write`
- [x] "Delete" per row: native `confirm("Delete this decision? The record of it is lost.")` → toast "Decision deleted"; error "Could not delete the decision" — `[data-decision-action="delete"]` → `DELETE /api/artifacts/{id}/decisions/{decision_id}` — `can_write` (React: `ConfirmAction` instead of the native confirm)
- [x] "Record a decision" opens an empty form — `#pd-decision-new` — `can_write`
- [x] "Suggest from" version select (live versions, head selected) + "Suggest" (disabled with tooltip "No server-side model is configured — an admin sets one in the AI config", else "Draft decisions from what changed in a version — you review before saving"); busy "Reading v{n}..."; error "Could not get suggestions"; none → "The model found no decision to propose for v{n}." — `#pd-decision-suggest-version`, `#pd-decision-suggest` → `POST /api/artifacts/{id}/versions/{n}/decision-suggestions` — `can_write` and live versions exist (`suggest_available` = can_write and model configured)
- [x] "Suggested decisions — nothing is saved until you record one": draft cards (title, outcome badge, statement, rationale, "Based on N comment(s)" details listing thread snippets or "Source details unavailable"), "Review and accept" (prefills form with the version) and "Discard" — `#pd-decision-drafts`, `renderDraft` (thread details via `GET /api/artifacts/{id}/comments`) — `can_write`
- [x] Form "Record a decision" / "Edit decision": Decision (required, max 200, "One line: what was decided"), Outcome (Accepted/Rejected/Deferred), Decided by (optional, "e.g. CEO, product review"), Decided on (date, optional; sent only when changed on edit), Version (None + live versions), Statement and Rationale (Markdown, max 20000), Replaces (Nothing + accepted, non-superseded decisions other than itself, plus the current one), "Comments it came from" checkboxes (first 50 threads + selected, each with Show/Hide detail: author · v · status, quote, body, "Editor's note: …", "Open the thread") — `#pd-decision-form`, `openForm`, `fillSupersedes`, `fillSources` ← `GET /api/artifacts/{id}/comments` — `can_write` (React: `DialogShell`)
- [x] Save: empty title → "Give the decision a title."; create → `POST /api/artifacts/{id}/decisions`, edit → `PATCH /api/artifacts/{id}/decisions/{decision_id}` (create drops null fields); toast "Decision saved"; error "Could not save the decision"; "Cancel" closes — `#pd-decision-save`, `#pd-decision-cancel` — `can_write`
- [x] After any change the decisions body and section status are re-fetched by re-requesting this page's HTML and swapping `#pd-decisions-body` (fallback full reload), the card is kept in view, and the knowledge map reloads (`artifact-links-changed`) — `refreshDecisions` → `GET /artifacts/{id}` (HTML) — `can_write` (React: replace with `GET /api/artifacts/{id}/decisions`) (React: invalidates `GET /api/artifacts/{id}/decisions`)

## Comments

- [x] Section "Comments" (collapse `artifact-comments`), status "{n} open" / "none open", updated from API counts — `#pd-comments-section` — all
- [x] Editor intro "Readers comment on passages on the review page, or send a document comment (often from their assistant). Fold them into a new version, then mark each addressed in that version." + fold sentence "_Incorporate into a new version_ opens a chat about this artifact with that request ready to send — the version and the status change are yours to approve there." (when `fold_url`) + "Comments are private to their authors: only Editors see every comment." (when not visible to everyone) — `#pd-comments .pd-note` — manage+
- [x] Non-editor intro: scope box "Only Editors see every comment here; you see your own." (scope own) or "Comments from everyone who works on this artifact."; invite "Comment on a passage on the review page, or write a document comment below — your notes or a complete suggested text, in Markdown." when `may_comment`; else "This artifact is in the trash, so it takes no new comments." / "Your access lets you read this artifact but not comment on it."; always "Only Editors publish new versions." — `[data-pd-comment-scope-own]`, `[data-pd-comment-scope-all]`, `[data-pd-comment-invite]`, `[data-pd-comment-closed]` (re-applied from API) — read, contribute
- [x] "Show" filter Open (default) / Addressed / Dismissed / All, reloads list — `#pd-comments-status` — all
- [x] Counts "{open} open · {addressed} addressed · {dismissed} dismissed" — `#pd-comments-counts` — all
- [x] List loads ("Loading…"), errors "Could not load comments[: …]"; empty "No open comments." / "No comments here." + " You see only your own comments." when scope own; paged — `#pd-comments-list`, `load` → `GET /api/artifacts/{id}/comments?status=…` — all (React: skeleton while loading, D19) (React: `LongList`, first ten then "Show all", quick filter past six)
- [x] Card: heading = document title, else first line without `#`, else "Document comment" (document) or “quoted passage” (≤120 chars); badge "document"/"passage"; status badge "Open" / "Addressed in v{n}" / "Dismissed"; meta "{author|a reader} · on v{n} · {k} reply/replies · {time}"; 3-line preview (≤280 chars); "Note: {status_note}" — `card` — all (decided: status as plain text, no badge)
- [x] "Show full comment" / "Hide" renders the body as Markdown lazily (documents and >3 lines) — `card` toggle, `renderMarkdown` — all
- [x] "Open on the page" (passage comments) → `{review_url}?v={n}`, new tab — `card` — all, not `no-host`
- [x] "Incorporate into a new version" link → `/chat?artifact={share_id}&comment={thread_id}` (same tab) — `actionsFor` (`data-fold-url`) — manage+, open comment, not final/trashed, `user_may_start_chat`
- [x] "Mark addressed in" + version select (live versions, newest first) → toast "Marked addressed in v{n}" — `actionsFor` → `PATCH /api/artifacts/{id}/comments/{thread_id}` `{status:"addressed", addressed_in_version}` — manage+, open comment
- [x] "Dismiss": confirm "Dismiss this comment?" / "It stays in the list as dismissed; its author can see that." → toast "Comment dismissed" — `actionsFor` → `PATCH …/comments/{thread_id}` `{status:"dismissed"}` — manage+, open comment
- [x] "Reopen" on addressed/dismissed → toast "Comment reopened" — `actionsFor` → `PATCH …/comments/{thread_id}` `{status:"open"}` — manage+
- [x] "Withdraw" own open comment: confirm "Withdraw your comment?" / "It stays in the list as withdrawn." → toast "Comment withdrawn" — `actionsFor` (`row.mine`) → `PATCH …/comments/{thread_id}` `{status:"dismissed"}` — read, contribute (own comments)
- [x] Status-change errors "Could not update the comment" / "Request failed: …" — `#pd-comments-err` — all
- [x] "Write a document comment" box, shown only when API `may_comment`: Title (optional, "Positioning — round 1", max 200), "Comment (Markdown)" (max 204800), "Post" (busy "Posting…"), "About v{head} (the current version)."; empty → "Write the comment first."; success toast "Comment posted", clears fields, filter back to Open; error "Could not post the comment" — `#pd-comments-send`, `#pd-comments-submit` → `POST /api/artifacts/{id}/comments` `{body, title?}` — all with `may_comment` (contribute+ always; read when `comments_open`), not trashed

## Knowledge map (connections) and related links

- [x] Section "Knowledge map" (collapse `artifact-connections`), status "related artifacts, references and decisions" — `#pd-connections-section` — all
- [x] Map / List segmented toggle, choice stored in localStorage `agnes.artifact.connections.view` (default map) — `#pd-connections-view`, `artifact_connections.js` — all (React: same key, read and written with try/catch)
- [x] Map lazily loads `vendor/cytoscape.min.js` and the graph when scrolled into view ("Loading…", error "Could not load the context map.") — `#pd-context-panel`, `artifact_context.js` `start` → `GET /api/artifacts/{id}/context` — all (React: the shared `KnowledgeMap` pattern instead of cytoscape)
- [x] Empty "No connections yet — add a related artifact or link to one from the document." (fewer than 2 nodes or no edges) — `#pd-context-empty` — all
- [x] Graph: centre round-rectangle, artifacts ellipse (final/draft colours), decisions diamond (accepted/rejected/deferred/superseded colours, "(superseded)" label); edge styles Related solid, References arrow, Decision dotted, Supersedes dashed arrow; theme tokens re-read on theme change — `stylesheet`, `render` — all (decided, Václav 2026-10-29: the shared pattern draws nodes and edges; no per-type shapes or edge styles) (TEAG-1146: node size follows Jinja's `SIZES`, centre > decision > artifact, through node weights)
- [x] Layout toggle Force / Rings (default rings when >10 nodes), stored in localStorage `agnes.artifact.connections.layout` — `segmented` — all (decided, Václav 2026-10-29: the shared pattern lays the map out; no Force/Rings toggle, node shapes or edge styles) (TEAG-1146: above 10 nodes, Jinja's default, the map uses the pattern's `rings` layout: centre, artifacts, then decisions on concentric rings 90 px apart, 60 px under 520 px wide, as `concentric` `minNodeSpacing`; the canvas is 540 px tall as `.pd-context__canvas`)
- [x] Zoom +, −, fit; Ctrl/⌘+wheel zoom; tap node selects (fades others, lights edges); tap background re-selects centre; double-tap opens artifact (`AgnesNav.go`) or reveals decision — `#pd-context-zoom-in/out/fit`, `pick`, `onWheel` — all (React: the pattern's own zoom and selection)
- [x] Side panel: type caption ("This artifact", "Artifact · Final/Draft", "Decision · Outcome[ · superseded]"), title, "Open artifact →" or "Show in Decisions" (expands Decisions, opens the row), neighbours grouped "Artifacts · n" / "Decisions · n" (8 shown, "+N more" / "Show fewer", hover highlights node), footer "{n} artifacts, {n} decisions, {n} links" — `selectionBlock`, `neighbourBlock`, `renderSide` — all (React: caption, title and "Open artifact →" / "Show in Decisions" under the map) (TEAG-1146: the footer counts are the legend counts; the neighbour list stays decided)
- [x] Legend row of node kinds and edge kinds present — `#pd-context-legend`, `renderLegend` — all (React: the pattern's group legend) (TEAG-1146: the `bare` map drew no legend; it now shows the group legend (`legend`) with a count per type; edge kinds stay unlisted because the pattern draws one edge style, decided 2026-10-29)
- [x] Node labels: every node labelled below it, wrapped at 140 px, hidden under 6 px zoom (`text-max-width`, `min-zoomed-font-size`) — `stylesheet` — all (TEAG-1146: in rings every node is offered a label, cut at 24 characters with the full title on hover, and a label that would cover another label or node is skipped; the map's parts no longer re-lay out on every render)
- [x] Map reloads on `artifact-links-changed` (link added/removed, decision saved) — `artifact_context.js` — all (React: query invalidation)
- [x] List view groups: "Related · n" ("Nothing linked yet."), "References · n" ("This document links to no other artifact."), "Referenced by · n" ("No other artifact links here."); each row: status dot, title link `/artifacts/{id}`, Final/Draft chip, "v{source_version}" for references; load error "Could not load the links." — `#pd-links-panel`, `artifact_links.js` `render` → `GET /api/artifacts/{id}/links` — all
- [x] Remove related (× "Remove link to {title}") — `unlink` → `DELETE /api/artifacts/{id}/related/{target_id}` — manage+, not trashed
- [x] "Add a related artifact…" combobox: ≥2 chars, 250 ms debounce, up to 8 results excluding self and already related, Final/Draft chip, "Add"; "No matching artifact"; Arrow/Escape keyboard, outside click closes; errors shown in `#pd-links-status` — `#pd-links-search`, `#pd-links-results` → `GET /api/artifacts?include_trashed=false&limit=25&q=…`, `link` → `POST /api/artifacts/{id}/related` `{target}` — manage+, not trashed (React: search box with Add buttons)

## Links to share

- [x] Section "Links to share" (collapse `artifact-links`, collapsed by default), status "where this artifact can be opened: reader, review, presentation, raw" — `#pd-links` — all, not `no-host`
- [x] Rows Reader / Review / Presentation (`url#present`) / Raw: label, URL (tooltip), copy icon ("Copy {label} link", toast "Link copied"), open icon (new tab) — `.pd-share`, `.pd-copy` — all, not `no-host` (React: `CopyValue` + Open)

## Lifecycle (status, expiry, reminders)

- [x] Section "Lifecycle" (collapse `artifact-settings`, collapsed), status "Final" / "Draft" — `#pd-settings` — manage+, not trashed
- [x] Note "Draft — work in progress; you can still change anything. Final — the finished, agreed version; readers see a Final badge." — manage+
- [x] Status select Draft/Final — `#pd-status` — manage+
- [x] "Valid until" date, enabled only while status is Final (toggles live) — `#pd-expires` (`expiry_date_input` filter) — manage+ (React: shown only while Final)
- [x] "Remind before expiry (days)" number 0–365, placeholder "Default ({effective days})", hint "0 turns reminders off; leave blank for the instance default." or, disabled, "An admin enforces one reminder lead time for every artifact." — `#pd-remind-days` — manage+
- [x] "Send to agent" text (shows the agent slug, resolved server-side from the stored id; placeholder "Agent slug (optional)"); disabled for non-owners with hint "Only the owner can choose the agent — it runs as the owner." — `#pd-remind-agent` (`remind_agent_ref`) — manage+ (editable owner+)
- [x] "Also remind editors" checkbox — `#pd-remind-editors` — manage+
- [x] Note "Expiry marks the content as out of date; it does not remove access or stop live data." — `#lifecycle` — manage+
- [x] Every Final entry point (status select, "Mark as final" menu item, list row and bulk bar, reader status bar link to `?mark=final`) opens one shared window (`useMarkFinal`): "Add to the Brain" box, editable description, reach line; editors see "Ask the owner to add it to the Brain."; a Brain Artifact shows a badge with Remove — manage+ (replaces the Library teaser)
- [x] "Save": body `{status}` + `expires_at` (only when Final and changed; empty = null) + `expiry_reminder_days` (null when blank; skipped when enforced; must be whole 0–365 else alert "Remind before expiry (days) must be a whole number between 0 and 365.") + `expiry_remind_editors` + `expiry_reminder_agent_id` (only when edited; empty = null); busy "Saving…"; toast "Status saved", reload; error alert "Could not save the status" — `#pd-save-settings` → `PATCH /api/artifacts/{id}` — manage+ (React: `useFormSections`, refreshes in place)

## For readers (presentation, document menu)

- [x] Section "For readers" (collapse `artifact-readers`), status "{Presentation off|Present from the menu|Opens as a presentation}[ · author's slides][ · menu off | · N shortcut(s) hidden]" — `#pd-readers` — manage+, not trashed
- [x] Intro "What a reader sees when they open this document — whether it plays as a slide presentation, whether the document menu shows, and which of its shortcuts you choose to show." — manage+
- [x] Slides source: "**Slides by the author.** This document marks N slides of its own; presentation mode plays them exactly as written." + " Choose “Open as a presentation” so readers start in it." (when not `start`), or "**Not built as slides.** Presentation mode cuts this document into slides itself, at its horizontal rules or main headings. A deck published with each slide marked (`<section class="slide">`) plays as its author laid it out."; omitted when unknown — `#pd-slides-source` (`author_slides` via `author_slide_count(svc.read_html_text)`) — manage+
- [x] "Presentation" select Off / Available from the menu / Open as a presentation (hint "Whether readers can turn this document into a slide presentation.") — `#pd-presentation` — manage+
- [x] "Show document menu" checkbox (hint "A small menu on the document: copy link, comment, versions, present and more."); unticking disables the shortcuts fieldset — `#pd-reader-menu` — manage+
- [x] "Menu shortcuts" fieldset grouped Primary (Copy link, Comment — hint "Shown to readers who may comment"), Read (Present as slides — hint "Unavailable: presentation is off" when off; Version history; Download Markdown), AI ("Ask {brand} / {brand} chat" — hint "Ask {brand} when it is on for this document, otherwise Open in {brand} chat"; Copy for an AI assistant), Footer (About artifacts); checked = not in `reader_menu_hidden` — `#pd-menu-items`, `[data-menu-item]`, `_reader_menu_items_context` — manage+ (React: one toggle per shortcut, labelled "{group} · {label}", shown while the menu is on)
- [x] Note "Hiding a shortcut does not restrict access through its URL." + "Show all" (ticks every shortcut, client-only) — `#pd-menu-items-show-all` — manage+ (decided, Václav 2026-10-29: per-shortcut toggles, no "Show all")
- [x] "Save" → `{presentation, reader_menu, reader_menu_hidden:[unchecked keys]}`; toast "Saved", reload; error "Could not save" — `#pd-save-readers` → `PATCH /api/artifacts/{id}` — manage+

## Cover

- [x] No cover control on the Jinja page (cover is set elsewhere; `ArtifactDetail.cover_url` / `PUT|DELETE /api/artifacts/{id}/cover` exist but are not used here) — n/a — n/a (decide: keep absent)

## Ask {brand} (artifact chat)

- [x] Section "Ask {brand}" (collapse `artifact-chat`), status "On" / "Off"; absent from markup when the switch is off — `#pd-chat` — manage+, not trashed, `chat-switch`
- [x] Intro "A companion chat beside the document, grounded in what the reader sees. Turning it on adds “Ask {brand}” to the reader menu and to this page." — manage+, `chat-switch`
- [x] Checkbox "Ask {brand} on this document" (hint "Readers can ask questions about the document, side by side with it.") — `#pd-chat-enabled` — manage+, `chat-switch`
- [x] "Agent" select: "None", the viewer's own agents "{name} ({slug})", plus "{name} — pinned by another editor" when the current pin is not theirs; hint "Optional. A pinned agent lends only its instructions — each reader chats with their own access, never the agent owner’s. Only agents you own are listed." — `#pd-chat-agent` (`chat_agent_options` from `agents_repo().list_for_user`) — manage+, `chat-switch`
- [x] "Suggested questions" textarea, one per line (placeholder "What changed since last quarter?"), hint "One question per line, up to {max} — short, concrete questions a reader would ask, at most {max_chars} characters each. Readers get them as chips that fill the question in for them to send, until the conversation starts." — `#pd-chat-questions` (`chat_questions_limits` = `CHAT_QUESTIONS_MAX`, `CHAT_QUESTION_MAX_CHARS`) — manage+, `chat-switch`
- [x] "Save" sends only changed fields (`chat_enabled`, `chat_agent_id` with "" → null, `chat_suggested_questions` trimmed non-empty lines); nothing changed → toast "Nothing to save"; else toast "Saved", reload; error "Could not save" — `#pd-save-chat` → `PATCH /api/artifacts/{id}` — manage+, `chat-switch`

## Data (live data, backing account, cadence, remote tables, security review)

- [x] Section "Data" (collapse `artifact-data`, collapsed when mode none), status "No live data" / "Same for everyone" / "Each reader sees their own", then live from manifest/review ("Same for everyone · refreshed {rel}|last refresh failed|not refreshed yet", "Each reader sees their own · data released|data held") — `#pd-data` — manage+, not trashed (React: `dataMeta` reads the manifest and the code review the section loads; audit row U42)
- [x] Intro "An artifact can show live numbers from the catalog. Choose whose access the numbers are fetched with." — manage+
- [x] Mode cards (radiogroup, whole card clickable): "No live data" — "The artifact shows only what is written in it."; "Same data for everyone" — "Runs under a technical account an admin set up. Everyone who can open the artifact sees the same numbers."; "Each reader sees their own" — "Runs as the person reading, with their own access. Two readers may see different numbers. Only authors an Admin approved may choose this, and each version's code is security-checked before readers' data appears." — `#pd-data-mode`, `syncModeCards` — manage+
- [x] Shared card extra (shown while Shared is picked): "Technical account" select ("Choose an account…" + active service accounts with a non-empty Artifact audience; option suffix " (cannot read {tables})") — `#pd-data-identity` (`backing_accounts` = `_artifact_backing_accounts` + `_mark_unreadable_tables` via `svc.tables_unreadable_by`) — manage+
- [x] "Open account ↗" to `/admin/users/{id}` (hidden until an account is picked) — `#pd-data-identity-open` — page-admin
- [x] Audience hint "May serve readers in: {groups}" / "This account may not serve any group yet." / "Pick the account the numbers are fetched with." — `#pd-data-identity-audience`, `showAudience` — manage+
- [x] Unreadable warning "This account cannot read {tables}, which your queries use. An admin has to give it access before it can fetch these numbers, or pick another account." — `#pd-data-identity-reads` — manage+
- [x] Explain "The numbers are fetched with this account's access, not yours or the reader's. An admin manages its access and who it may serve." and "Only accounts an admin enabled for artifacts (Artifact audience) are offered." — `#pd-data-identity-explain`, `#pd-data-identity-offered` — manage+
- [x] Admin note: "{n} other service account(s) is/are not enabled — enable one in Admin → Users → Service accounts" (link `/admin/users#sa-table`) or "Manage service accounts" — `_sa_admin_note` (`_artifact_unoffered_service_accounts`) — page-admin
- [x] No account available: "No technical account is available for artifacts yet. Ask an admin to allow a technical account for artifacts — they choose which groups it may serve." (+ admin note) — `.pd-mode__empty` — manage+
- [x] Viewer card lock: radio disabled (card `is-locked`) when the manager is not an approved author and mode is not already viewer — `_viewer_locked` (`is_approved_author`) — manage+ (decided: the card stays choosable and Save is disabled for a manager who may not pick it)
- [x] Viewer card note: admin "You're an Admin, so you can always choose this. Other authors need to be in the “{group}” group." + "Manage group" (`/admin/access?group={id}`); approved "You can choose this — you're in the “{group}” group."; else "Only members of the “{group}” group and Admins can choose this. Ask an admin to add you." — `#pd-data-viewer-authors` (`viewer_authors`, `AUTHORS_GROUP`) — manage+ (link page-admin)
- [x] "Refresh at most" select: Hourly / Every 6 hours / Daily (+ "Every {s} seconds (current)" when the stored value is not a choice); hint "The shortest gap between two data refreshes: readers opening the artifact more often reuse the last result, so a busy artifact never hammers the warehouse." — `#pd-data-cadence` (`_ARTIFACT_CADENCE_CHOICES`) — manage+
- [x] "Advanced" (open when on): "Allow queries on warehouse tables that are queried live (slower, may incur warehouse cost)" — `#pd-data-remote` — manage+, only when some registered table has `query_mode='remote'` (`_any_remote_table_registered`)
- [x] "Save data settings": Shared without account → "Choose the technical account the numbers are fetched with." / "No technical account is available yet — ask an admin to allow one for artifacts."; sends `{data_mode, refresh_min_interval_s, remote_allowed?, data_identity_user_id?}`; toast "Data settings saved", reloads manifest and review in place; 409 `audience_exceeded` etc. inline "Could not save data settings" — `#pd-data-save` → `PUT /api/artifacts/{id}/data-settings` — manage+ (service enforces ART-1: viewer needs approved author, shared needs audience-covering account)
- [x] "Refresh now": busy "Refreshing…", queues refresh, polls the manifest every 2 s up to 15 times until `generation` changes, toast "Refresh requested"; error "Could not start the refresh" — `#pd-data-refresh` → `POST /api/artifacts/{id}/data/refresh`, `GET /api/artifacts/{id}/data` — manage+
- [x] Status line with dot (fresh/failed): "Live data is off for this artifact." / "Each reader's numbers are fetched when they open the artifact." / "Data as of {time}" or "Not refreshed yet — press Refresh now to fetch the first numbers." + " · next refresh possible {time}" / " · a refresh is possible now" + " · the last refresh of a query failed"; load error message — `#pd-data-status`, `renderStatus` ← `GET /api/artifacts/{id}/data` — manage+ (decided: a failed line is drawn in the danger colour instead of a dot)
- [x] Queries table Query / Description / Rows / Refreshed / Last error; query with SQL expands "▸ name" to a `<pre>` row ("Show the SQL"); rows "n (capped)"; "never"; error text + "tried {time}"; empty "Turn live data on to see the queries this artifact asks for." / "The current version asks for no data."; paged — `#pd-data-queries-tbody`, `renderQueries` — manage+ (decided: one collapsible row per query, the SQL opens in the row; no paging)
- [x] Error box — `#pd-data-err` — manage+
- [x] Security check panel "Security check for per-reader data" (hidden unless mode viewer; API `applies`) with note "Each reader's own rows reach this artifact's script, so their data appears only for a version whose author an Admin approved for per-reader data and whose code passed an automatic security check (or that an Admin approved)." — `#pd-review`, `codeReview` → `GET /api/artifacts/{id}/code-review` — manage+
- [x] Review headline by state: pending "Checking this version — readers' data appears once the check passes."; approved "Approved — readers see their own data."; flagged "Held — the check found a way this version's script could send readers' data off the page."; needs_admin "Held until an Admin approves this version." (+ " This instance has no automatic check (no server-side model, or the check is switched off), so an Admin approves each version." when not automatic); error "Held — the check could not finish. Re-run it."; none "Not checked yet — it starts when readers open this version."; approved but author unapproved "Held — the author of this version is not approved for per-reader data." — `#pd-review-summary`, `#pd-review-dot` — manage+
- [x] Author line "Author of v{n}: approved for per-reader data." / "Held: the author of v{n} is not approved for per-reader data — an Admin adds them to the “{group}” group in Admin → Access."; reviewer note "Checked by {reviewer} at {time} — {note}"; findings "[severity] where: why" + trace — `#pd-review-author`, `#pd-review-note`, `#pd-review-findings` — manage+
- [x] "Re-run check" (Editors only when never run or error; Admin always), busy "Requesting…", error "Could not re-run the check" — `#pd-review-rerun` → `POST /api/artifacts/{id}/code-review/rerun` — manage+
- [x] Admin decision: reason textarea "Admin decision for this version — reason (required, stored on the version)" (max 1000), "Approve anyway" / "Revoke approval"; empty reason → "Write the reason first — it is stored on the version."; toast "Approved for readers' data" / "Approval revoked"; error "Could not save the decision" — `#pd-review-admin` → `POST /api/admin/artifacts/{id}/code-review` `{decision: approve|revoke, reason}` — page-admin

## Access requests

- [x] Section "Access requests" (hidden until a pending request exists) listing requester name + email, relative time (`AgnesWhen`), message — `#access-requests`, `#pd-ar-list`, `#pd-ar-template`, inline script `render` → `GET /api/artifacts/access-requests?artifact_id={id}` (pending only) — owner+, not trashed
- [x] "Approve as Reader" / "Decline": buttons disabled while saving, row removed on success, section hides when empty; error "{detail}" or "Could not save the decision (n)." — `[data-ar-approve]`, `[data-ar-decline]`, `decide` → `POST /api/artifacts/access-requests/{request_id}/decision` `{decision: approve|decline}` — owner+, not trashed

## Access analytics

- [x] Section "Access analytics" (collapse `artifact-analytics`, collapsed when off), status "recording on|off · {n} open(s)" — `#pd-analytics` — manage+ (also on trashed)
- [x] "Record who opens this artifact" toggle saves immediately; toast "Recording turned on" / "Recording turned off"; failure reverts with toast "Could not change the recording setting" — `#pd-readership-enabled` → `PATCH /api/artifacts/{id}` `{readership_enabled}` — manage+
- [x] Note "Who opened the artifact and which version is recorded only while this is on, at most once per reader every 15 minutes. Visitors of a public link are counted without a name." — manage+
- [x] Tiles Total opens / Unique readers / Anonymous opens / Last opened ("Never") — `#pd-reads-total`, `#pd-reads-unique`, `#pd-reads-anonymous`, `#pd-reads-last` ← `GET /api/artifacts/{id}/reads` — manage+
- [x] Summary "Recording is off — these numbers stop growing until you turn it back on." / "Recording is off. Turn it on to see who opens this artifact." / "Nobody has opened this artifact since recording was turned on."; load error "Could not load access analytics" — `#pd-readers-summary` — manage+
- [x] Readers table Reader (name + email, or "Public link, no sign-in") / Version / Opens / Last opened; paged — `#pd-readers-tbody` — manage+

## Webhooks (owner/manager) and Watch this artifact (others)

- [x] Role split: "Webhooks" for manage+ when owner or not a page-admin; otherwise "Watch this artifact" (a page-admin on someone else's artifact gets Watch) — `{% if can_manage and (is_owner or not is_page_admin) %}` — manage+ / others
- [x] Section "Webhooks" (collapse `artifact-notifications`, collapsed), status "{n} webhook(s)" — `#pd-notifications`, `ownerPanel` — manage+ (not page-admin on others' artifacts), also on trashed (list only) (decided: the meta does not count webhooks; the list loads inside the section)
- [x] Intro "Tell a system — or your own agent — when something happens to this artifact. Only you and the other managers see these." ("— or your own agent —" omitted when `personal-agent`) — `.aw-intro` — Webhooks audience (decided: always names your agent; the personal-agent variant is not distinguished)
- [x] Table Sends to / When / Status / actions; "Loading…"; empty "Nothing yet — send changes to a URL or to your agent below."; errors "Could not load webhooks" — `#pd-webhooks-tbody`, `refresh` → `GET /api/artifacts/{id}/webhooks` + `GET /api/artifacts/{id}/watches` — Webhooks audience
- [x] URL webhook row: "URL" kind, URL, "Auth header: {name}", events (New version, Comment, Read), status mark Active/Disabled + "{n} failed delivery/deliveries in a row"; "Send test" (inline result "Sending a test…", "Test delivered — HTTP {code} in {ms} ms", "Test failed — …", "Your agent is running — its answer reaches you like a real one."), "How to verify" (guide without secret), "Remove" (confirm "Remove this webhook?" / "It stops receiving change notifications." → toast "Webhook removed") — `hookRow` → `POST /api/artifacts/{id}/webhooks/{webhook_id}/test`, `DELETE /api/artifacts/{id}/webhooks/{webhook_id}` — Webhooks audience
- [x] Agent watch row: "My agent"/"My URL", channel name, "{agent} → {Agnes|Telegram|Slack}, {digest}", events, mark Paused/Active + "Nothing delivered yet" / "Last: {status} · {when} — {error}"; "Send test", "Remove" (confirm "Stop sending to your agent?" / "Your agent setup stays; only this artifact stops using it."; for a URL channel "Stop sending to this URL?" / "The channel stays in My watches; only this artifact stops using it." → toast "Removed") — `agentRow` → `POST /api/me/artifact-watch-channels/{channel_id}/test`, `DELETE /api/artifacts/{id}/watches/{watch_id}` — Webhooks audience
- [x] Agent names resolved for labels — `loadChannels` → `GET /api/v1/agents` — Webhooks and Watch audiences
- [x] "Add a webhook" form (absent on trashed): "Send to" cards "A URL" — "A signed POST to a system of yours." / "My agent" — "Your agent reads what happened and tells you what it means." (cards absent when `personal-agent`: URL only) — `#pd-webhook-form`, `[data-aw-target]`, `syncTarget` — Webhooks audience, not trashed (decided: a "Use a saved watch channel" button above the URL form that opens the shared watch dialog for any saved channel, agent or URL, as on the Artifacts list; that dialog starts on a channel the artifact does not use yet, marks the ones it does, and leaves your default channel as it is)
- [x] URL target: "Receiver URL" (placeholder "https://example.com/hooks/agnes"), "Send test" before saving ("Enter the receiver's URL first.", "Sending a test delivery…", "Test delivered — HTTP {code} in {ms} ms", "Test failed — {error|HTTP code} ({ms} ms)"), optional auth header name/value (both or neither: "Fill in both the auth header name and its value, or leave both empty."; hint "For receivers that need their own key, for example Authorization: Bearer … Stored encrypted and never shown again.") — `#pd-webhook-url`, `#pd-webhook-test-url`, `#pd-webhook-test-result`, `_aw_auth_header_fields.html` (`pd-webhook-header-name/value`) → `POST /api/artifacts/{id}/webhooks/test-url` `{url, auth_header?}` — Webhooks audience, not trashed
- [x] "When" event cards: New version (on) "A new version was published.", Comment (on) "Someone commented — on a passage or on the whole document.", Read (off) "Someone opened it.", Expiry (off) "It is about to expire, or has expired — timed by the reminder under Lifecycle." — `#pd-webhook-events` — Webhooks audience, not trashed
- [x] "Add webhook": no event → "Pick at least one event."; URL → `POST /api/artifacts/{id}/webhooks` `{url, events, auth_header?}` then the "Webhook created" guide with the secret, clears fields; agent → resolves/creates a channel, drops read/expiry ("Your agent hears about new versions and comments — pick one of those."), `POST /api/artifacts/{id}/watches` `{channel, events}` → toast "Your agent now hears about this artifact" (a URL channel: "Changes to this artifact now go to your URL"); errors "Could not create the webhook" / "Could not connect your agent" — `#pd-webhook-add`, `#pd-webhook-err` — Webhooks audience, not trashed
- [x] Agent target sub-form (`aw_mode='agent'`): "Your agent setup" select (agent channels "{name}[ (default)] — {description}" + "Set up my agent…") — `_artifact_watch_form.html` `#aw-channel`, `fillChannels` ← `GET /api/me/artifact-watch-channels` — Webhooks audience, not trashed, not `personal-agent` (decided: covered by the shared watch dialog)
- [x] Footer "To watch another artifact, use the eye on its row at Artifacts." (link `/artifacts`) — `.aw-aside` — Webhooks audience
- [x] Section "Watch this artifact" (collapse `artifact-notifications`, collapsed), status "Watching" when any — `#aw-panel`, `watchPanel` — read, contribute, manage-as-page-admin-on-others', page-admin (not owner); not trashed (decided: no "Watching" meta; the list loads inside the section)
- [x] Intro "Hear about new versions and comments — from your agent, which reads the change and tells you what it means, or at a URL of yours. Only you see this." + link "All my watches" (`/me/artifact-watches`) — `.aw-intro` — Watch audience
- [x] My watches list: "{channel} — {events}" + "Nothing delivered yet" / "Last: …"; "Stop watching" → toast "Stopped watching"; empty "You are not watching this artifact yet."; error "Could not load your watches" — `#aw-watch-list` → `GET /api/artifacts/{id}/watches`, `DELETE /api/artifacts/{id}/watches/{watch_id}` — Watch audience
- [x] Watch form (`aw_mode='watch'`): "Where changes go" select (all channels + "Set up a new one…"), "Tell me about" New version ("The owner published a new version.") / New comment ("Someone left a note on a passage."); "Watch this artifact" → no events "Pick at least one kind of change." → toast "You are watching this artifact"; error "Could not watch this artifact" — `[data-aw-form]`, `channelForm` submit → `POST /api/artifacts/{id}/watches` `{channel, events}` — Watch audience (decided: "Watch this artifact" opens the shared watch dialog)

### Shared channel form (both audiences, `_artifact_watch_form.html` / `channelForm`)

- [x] New-channel block shown when "Set up …" is picked or no usable channel exists — `[data-aw-new]` — Webhooks (agent), Watch
- [x] "What happens on a change" cards "My agent" — "It reads the change and writes you a short note about what it means." / "A URL" — "Agnes sends a signed notice to a system of yours." (watch mode only) — `[data-aw-kind]`, `syncKind` — Watch
- [x] "Agent" select of runnable agents (excluding `scratch`) + "Refresh agents" — `#aw-agent`, `loadAgents` → `GET /api/v1/agents?runnable=true` — Webhooks (agent), Watch
- [x] No agent CTA "Create a watcher agent": text "An agent reads each change and tells you what it means. You have none yet — one click creates **Artifact watcher** with this instruction and selects it here. You can fine-tune it later in the agent builder.", quoted instruction, "Create a watcher agent" (names "Artifact watcher", "… 2" on 409 `slug_taken`, up to 5) → "Created {name} and selected it. Review it in the agent builder ↗" (`/agents?open={id}`), "Copy instruction" ("Copied"), "Refresh agents" — `[data-aw-agent-cta]`, `[data-aw-create-agent]` → `POST /api/v1/agents` `{name, role, instructions, tone:"concise", status:"ready"}` — Webhooks (agent), Watch
- [x] Agents off: CTA becomes "Agents are turned off here" / "Agent profiles are off on this instance, so a change cannot run an agent. Use a URL instead, or ask an admin." and switches kind to URL — `loadAgents` catch — Webhooks (agent), Watch
- [x] "What your agent does with each change" textarea (default "When an artifact I watch changes, read the change, tell me in two sentences what changed and whether it affects me.", max 4000) — `#aw-instruction` — Webhooks (agent), Watch
- [x] "Where your agent's answer goes": Agnes ("Your Inbox and the agent's conversation history — see your conversations" → `/chats`), Telegram ("A message from the Agnes bot." / "Connect Telegram in Settings" → `/settings/notifications` / "Telegram isn't set up on this instance."), Slack ("A direct message from the Agnes app." / "Connect Slack: run /agnes link in Slack" / "Slack isn't set up on this instance."); unavailable surfaces disabled and fall back to Agnes — `[data-aw-deliver]`, `fillSurfaces` (`surface_status` from `GET /api/me/artifact-watch-channels`) — Webhooks (agent), Watch
- [x] URL channel fields: "Receiver URL" + auth header pair — `[data-aw-url-fields]`, `#aw-url`, `aw-header-name/value` — Watch
- [x] "Send" digest: Immediately / A summary every 15 minutes (default) / Hourly / Daily (hint "Several changes arrive as one message — fewer pings and fewer agent runs.") and "Name" (placeholder "Artifact watcher", hint "To pick it again for the next artifact.", max 64, auto-suggested "Artifact watcher"/"My URL" + number until typed) — `#aw-digest`, `#aw-name`, `suggestName` — Webhooks (agent), Watch
- [x] Channel creation validation "Give it a name, so you can pick it again." / "Enter the receiver's URL." / "Create a watcher agent first, then refresh the list." / "Tell your agent what to do with each change."; error "Could not set it up"; URL channel shows the secret in the guide titled "Channel created" — `createChannel` → `POST /api/me/artifact-watch-channels` — Webhooks (agent), Watch

### "Webhook created" guide dialog (`_webhook_guide.html`)

- [x] Title "Webhook created" (with secret) / "Channel created" / "How to verify deliveries" (no secret); "Close"; backdrop closes — `#aw-guide`, `AgnesWebhookGuide.open` — Webhooks and Watch audiences
- [x] "Signing secret" read-only field + "Copy" ("Copied"), warning "Shown only once. If you lose it, delete the webhook and create it again." — `[data-aw-guide-secret]` — same
- [x] "What it's for", "How to verify" text (x-agnes-signature = "sha256=" + hex HMAC-SHA256 of the raw body), language tabs Python / Node.js / Shell with snippets, "Copy code", "What a delivery looks like" example, note "For a quick test with webhook.site or a similar request inspector you can ignore the secret." — `[data-aw-guide-pane]` — same

## Transfer ownership

- [x] Section "Transfer ownership (Admin)" (collapse `artifact-transfer`, collapsed), status "admin only"; note "The new owner gets full control; you keep your current level." — `#pd-transfer` — page-admin (also on trashed)
- [x] "New owner user ID" (placeholder "usr_…") + danger "Transfer": empty → toast "Enter the new owner's user ID"; confirm "Transfer ownership?" → toast "Ownership transferred", reload — `#pd-new-owner`, `#pd-transfer-owner` → `POST /api/admin/artifacts/{id}/transfer-ownership` `{new_owner_user_id}` — page-admin

## Settings and Share from the web editor

- [x] Decided 2026-11-13: the editor's title menu has Share… (manage and up) and Settings… once the document exists; both open the viewer's Share dialog and Settings sheet over the editor, so lifecycle, access, comments, analytics, Space and pages, reader view, live data and notifications are reachable while editing. Rename stays the editor's own title field. Rotate link, password, owner offer, trash, Details and Versions stay in the viewer's Settings, one Back away; the draft is kept.

## Rail (paper theme only)

- [x] Facts: Status (status mark Draft / Final ready / In trash stopped), Reach, Password ("Set" / "Stored, inactive (not a public link)" / "None"), Head "v{n}", Content system (link "{title} v{n}" → `/artifacts/content-systems/{ref}`, or plain ref when unresolvable), Design system (link "{name} v{n}" → `/artifacts?view=systems&sel=design:{key}`, or plain ref), Your role (Reader/Commenter/Editor/Owner/Admin), Comments ("Anyone who can open it|Commenters and Editors · visible to everyone|each sees their own"), Updated (relative time) — `detail.side_rows`, `_head_content_system`, `_head_design_system` — all, `paper` (decided: the paper rail folds into one React layout; these facts are in the header subtitle, Lifecycle, People & access and Who sees what; Content system and Design system are the aside `Systems` box, `head_content_system` / `head_design_system` in the page context)
- [x] Owner block — `detail.owner(owner_label)` — all, `paper` (decided: paper rail folded; the owner is in the header subtitle)
- [x] Sharing block: visibility chip (`workspace` when instance + everyone, else `visibility_for("artifact", id)`), "{n} group(s) — see People & access" / "Not shared with any group yet — see People & access" — `#pd-vis-chip` — all, `paper` (decided: paper rail folded; sharing is in the header subtitle and People & access)

## Scripts, time formatting, shared behaviour

- [x] Script order (all `defer`): `js/issue_markdown.js` (Markdown renderer for comments/decisions), `js/detail_sections.js`, `artifacts/when.js`, `js/artifacts.js`, `js/artifact_watch.js`, `js/artifact_links.js`, `js/artifact_connections.js`, `js/artifact_copy_menu.js`, `js/artifact_context.js`, `js/artifact_decisions.js`, inline access-requests script (owner+, not trashed) — `block scripts` — all (n/a: one React bundle)
- [x] Server times rendered as `<time data-rel data-hydrated>` (ISO date fallback) and hydrated to D59 wording via `AgnesWhen.text`; future times "in a moment" / "in N min" / "in N h" / "in N day(s)"; tooltip `AgnesWhen.exact` (local weekday, date, time, zone + UTC in brackets unless offset 0) — `rel_time` macro, `hydrateRelTimes`, `relText`, `timeEl` — all (decided: D28 `Timestamp`)
- [x] `when.js` past wording: "just now", "N min ago", clock today, "Yesterday {clock}", "N days ago", short date after a week (year when not current); rehydrates `time[data-when]` every 60 s — `AgnesWhen` — all (decided: D28 `Timestamp`)
- [x] Decision dates printed `YYYY-MM-DD` (not hydrated) — `pd-decision__meta` — all (decided: D28 `Timestamp`)
- [x] Watch rows' "Last: … · {when}" uses `AgnesTime.formatRelative` under `look-next`, else `toLocaleString` — `artifact_watch.js` `ago` — Webhooks/Watch audiences (decided: D28 `Timestamp`)
- [x] All server/author text inserted via `textContent` / createElement; Markdown via `AgnesIssueMarkdown` (no innerHTML) — every module — all (React: text rendered by React; Markdown through the design-system renderer)
- [x] Every mutation reports outcome by toast (`appToast`) or inline error; most successful writes reload the whole page — `toast`, `reload` — all (React: toasts or inline errors; writes invalidate the queries instead of reloading)

## Per level summary

| Section                                                       | read                            | contribute                 | manage                     | owner                | page admin                                 |
| ------------------------------------------------------------- | ------------------------------- | -------------------------- | -------------------------- | -------------------- | ------------------------------------------ |
| Header: Open, Copy link + menu, Ask (if on), sticky bar       | yes                             | yes                        | yes                        | yes                  | yes                                        |
| Header: Edit / Edit with Agnes / Reopen as draft (web-editor) | –                               | –                          | yes                        | yes                  | yes                                        |
| Header: Share                                                 | –                               | –                          | –                          | yes                  | yes                                        |
| Header: Restore from trash                                    | –                               | –                          | (cannot open trashed)      | yes (trashed)        | yes (trashed)                              |
| ⋯ Rename, Move to trash (paper)                               | –                               | –                          | yes                        | yes                  | yes                                        |
| ⋯ Rotate link, Set/Change/Clear password (paper)              | –                               | –                          | –                          | yes                  | yes                                        |
| ⋯ Purge permanently (paper, trashed)                          | –                               | –                          | –                          | yes                  | yes                                        |
| Who sees what                                                 | read-only                       | read-only                  | + Change data              | + Change sharing     | + account link                             |
| My labels                                                     | yes                             | yes                        | yes                        | yes                  | yes                                        |
| People & access: groups, link reach, comment rules            | read-only                       | read-only                  | rules editable             | all editable         | all editable                               |
| People & access: People with access                           | –                               | –                          | –                          | yes                  | yes                                        |
| Summary and tags                                              | read (edit if head author)      | read (edit if head author) | edit                       | edit                 | edit                                       |
| Version history: list, Compare                                | yes                             | yes                        | yes                        | yes                  | yes                                        |
| Version history: Make current, Delete                         | –                               | –                          | yes                        | yes                  | yes                                        |
| Decisions                                                     | read (if any)                   | read (if any)              | write if `may_manage`      | write                | write                                      |
| Comments: list, filter                                        | own or all (`comments_visible`) | own or all                 | all                        | all                  | all                                        |
| Comments: post document comment                               | if `comments_open`              | yes                        | yes                        | yes                  | yes                                        |
| Comments: Withdraw own                                        | yes                             | yes                        | – (moderates instead)      | –                    | –                                          |
| Comments: Incorporate, Mark addressed, Dismiss, Reopen        | –                               | –                          | yes                        | yes                  | yes                                        |
| Knowledge map / links list                                    | yes                             | yes                        | + add/remove related       | + add/remove related | + add/remove related                       |
| Links to share                                                | yes                             | yes                        | yes                        | yes                  | yes                                        |
| Lifecycle                                                     | –                               | –                          | yes (agent field disabled) | yes                  | yes                                        |
| For readers                                                   | –                               | –                          | yes                        | yes                  | yes                                        |
| Ask {brand} settings (chat-switch)                            | –                               | –                          | yes                        | yes                  | yes                                        |
| Data + security check                                         | –                               | –                          | yes                        | yes                  | + Open account, admin note, Approve/Revoke |
| Access requests                                               | –                               | –                          | –                          | yes                  | yes                                        |
| Access analytics                                              | –                               | –                          | yes                        | yes                  | yes                                        |
| Webhooks                                                      | –                               | –                          | yes                        | yes                  | yes on own artifacts                       |
| Watch this artifact                                           | yes                             | yes                        | –                          | –                    | yes on others' artifacts                   |
| Transfer ownership                                            | –                               | –                          | –                          | –                    | yes                                        |
| Rail facts / Owner / Sharing (paper)                          | yes                             | yes                        | yes                        | yes                  | yes                                        |

On a trashed artifact (owner and page admin only): no Share, Rename, Move to trash, Rotate/Password stay (owner+), labels,
access editing, summary edit stays, decisions read-only, comment box, related-link editing, Lifecycle, For readers,
Ask settings, Data, Access requests and Watch are gone; Restore and Purge appear; Webhooks list stays without the add
form; Access analytics and Transfer stay.

## API endpoints used and their response models

All paths are under the main origin. `response_model` checked in `app/api/*.py`.

| Method | Path                                                         | Used by                                                                 | response_model                                                                    |
| ------ | ------------------------------------------------------------ | ----------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| PATCH  | `/api/artifacts/{id}`                                        | rename, rules, reach audience, lifecycle, for readers, chat, readership | `ArtifactOut`                                                                     |
| DELETE | `/api/artifacts/{id}`                                        | Move to trash                                                           | none (204)                                                                        |
| POST   | `/api/artifacts/{id}/restore`                                | Restore                                                                 | `ArtifactOut`                                                                     |
| DELETE | `/api/artifacts/{id}/purge`                                  | Purge                                                                   | none (204)                                                                        |
| POST   | `/api/artifacts/{id}/rotate-link`                            | Rotate link                                                             | `ArtifactOut`                                                                     |
| PUT    | `/api/artifacts/{id}/password`                               | set/change password                                                     | `ArtifactOut`                                                                     |
| DELETE | `/api/artifacts/{id}/password`                               | clear password                                                          | none (204)                                                                        |
| PUT    | `/api/artifacts/{id}/visibility`                             | public ↔ instance                                                       | `ArtifactOut`                                                                     |
| PUT    | `/api/artifacts/{id}/head`                                   | Make current version                                                    | `ArtifactOut`                                                                     |
| DELETE | `/api/artifacts/{id}/versions/{number}`                      | Delete version                                                          | none (204)                                                                        |
| PATCH  | `/api/artifacts/{id}/versions/{number}/summary`              | summary / public tags                                                   | `ArtifactVersion`                                                                 |
| POST   | `/api/artifacts/{id}/versions/{number}/summary/suggest`      | Generate with AI                                                        | `ArtifactSummarySuggestion`                                                       |
| GET    | `/api/artifacts/{id}/diff/{a}..{b}?fmt=json`                 | Compare → Changes                                                       | `ArtifactDiffJson`                                                                |
| POST   | `/api/artifacts/{id}/embed-codes`                            | Compare → Side by side                                                  | `ArtifactEmbedCodesResponse`                                                      |
| GET    | `/api/artifacts/tags`                                        | label autocomplete                                                      | `ArtifactTagsResponse`                                                            |
| PUT    | `/api/artifacts/{id}/tags`                                   | add/remove label                                                        | `ArtifactTagsUpdateResponse`                                                      |
| POST   | `/api/artifacts/working-copies`                              | Edit                                                                    | `WorkingCopyCreated`                                                              |
| GET    | `/api/artifacts/people?q=&limit=10`                          | person picker                                                           | `ArtifactPeopleSearchResponse`                                                    |
| GET    | `/api/sharing/groups`                                        | group picker                                                            | `list[ShareTargetResponse]`                                                       |
| PUT    | `/api/sharing/artifact/{id}`                                 | groups + people save                                                    | `ShareStateResponse`                                                              |
| GET    | `/api/artifacts/{id}/comments?status=`                       | Comments, decision sources                                              | `ArtifactCommentsResponse`                                                        |
| POST   | `/api/artifacts/{id}/comments`                               | Post                                                                    | `ArtifactCommentThread`                                                           |
| PATCH  | `/api/artifacts/{id}/comments/{thread_id}`                   | addressed/dismiss/reopen/withdraw                                       | `ArtifactCommentThread`                                                           |
| GET    | `/api/artifacts/{id}/decisions/{decision_id}`                | Edit decision                                                           | `DecisionOut`                                                                     |
| POST   | `/api/artifacts/{id}/decisions`                              | Record a decision                                                       | `DecisionOut` (201)                                                               |
| PATCH  | `/api/artifacts/{id}/decisions/{decision_id}`                | Save edit                                                               | `DecisionOut`                                                                     |
| DELETE | `/api/artifacts/{id}/decisions/{decision_id}`                | Delete decision                                                         | none (204)                                                                        |
| POST   | `/api/artifacts/{id}/versions/{number}/decision-suggestions` | Suggest                                                                 | `DecisionSuggestions`                                                             |
| GET    | `/artifacts/{id}` (HTML)                                     | decisions refresh by re-fetching the page                               | n/a (HTML) — React uses `GET /api/artifacts/{id}/decisions` (`DecisionsResponse`) |
| GET    | `/api/artifacts/{id}/context`                                | Knowledge map                                                           | `ArtifactContextResponse`                                                         |
| GET    | `/api/artifacts/{id}/links`                                  | Links list                                                              | `ArtifactLinksResponse`                                                           |
| POST   | `/api/artifacts/{id}/related`                                | add related                                                             | `ArtifactRelatedCreated`                                                          |
| DELETE | `/api/artifacts/{id}/related/{target_id}`                    | remove related                                                          | none (204)                                                                        |
| GET    | `/api/artifacts?include_trashed=false&limit=25&q=`           | related search                                                          | `ArtifactListResponse`                                                            |
| GET    | `/api/artifacts/{id}/data`                                   | Data status + queries                                                   | `ArtifactDataResponse`                                                            |
| POST   | `/api/artifacts/{id}/data/refresh`                           | Refresh now                                                             | `ArtifactRefreshQueued`                                                           |
| PUT    | `/api/artifacts/{id}/data-settings`                          | Save data settings                                                      | `ArtifactDataSettings`                                                            |
| GET    | `/api/artifacts/{id}/code-review`                            | Security check                                                          | `ArtifactCodeReview`                                                              |
| POST   | `/api/artifacts/{id}/code-review/rerun`                      | Re-run check                                                            | `ArtifactCodeReview`                                                              |
| POST   | `/api/admin/artifacts/{id}/code-review`                      | Approve anyway / Revoke                                                 | `ArtifactCodeReview`                                                              |
| POST   | `/api/admin/artifacts/{id}/transfer-ownership`               | Transfer                                                                | `ArtifactOut`                                                                     |
| GET    | `/api/artifacts/{id}/reads`                                  | Access analytics                                                        | `ArtifactReadsResponse`                                                           |
| GET    | `/api/artifacts/access-requests?artifact_id=`                | Access requests                                                         | `AccessRequestList`                                                               |
| POST   | `/api/artifacts/access-requests/{request_id}/decision`       | Approve / Decline                                                       | `AccessRequestDecided`                                                            |
| GET    | `/api/artifacts/{id}/webhooks`                               | Webhooks table                                                          | `ArtifactWebhooksResponse`                                                        |
| POST   | `/api/artifacts/{id}/webhooks`                               | Add webhook                                                             | `ArtifactWebhook`                                                                 |
| DELETE | `/api/artifacts/{id}/webhooks/{webhook_id}`                  | Remove webhook                                                          | none (204)                                                                        |
| POST   | `/api/artifacts/{id}/webhooks/{webhook_id}/test`             | Send test                                                               | `DeliveryTestResult`                                                              |
| POST   | `/api/artifacts/{id}/webhooks/test-url`                      | Send test before save                                                   | `DeliveryTestResult`                                                              |
| GET    | `/api/artifacts/{id}/watches`                                | agent rows / my watches                                                 | `ArtifactWatchesResponse`                                                         |
| POST   | `/api/artifacts/{id}/watches`                                | agent target / Watch                                                    | `ArtifactWatch`                                                                   |
| DELETE | `/api/artifacts/{id}/watches/{watch_id}`                     | Remove / Stop watching                                                  | none (204)                                                                        |
| GET    | `/api/me/artifact-watch-channels`                            | channel picker, surface status                                          | `WatchChannelsResponse`                                                           |
| POST   | `/api/me/artifact-watch-channels`                            | new channel                                                             | `WatchChannel`                                                                    |
| POST   | `/api/me/artifact-watch-channels/{channel_id}/test`          | Send test (agent row)                                                   | `DeliveryTestResult`                                                              |
| GET    | `/api/v1/agents` and `/api/v1/agents?runnable=true`          | agent names, agent picker                                               | **none** (untyped `list_agents`, `app/api/agents_admin.py`)                       |
| POST   | `/api/v1/agents`                                             | Create a watcher agent                                                  | **none** (untyped `create_agent`, status 201)                                     |

Only the two `/api/v1/agents` routes lack a `response_model`; every other endpoint the page calls is typed.

## Server-side context with no API today

The React head needs these from a new or extended endpoint (suggest one `GET /api/artifacts/{id}/page-context`, typed,
or fields added to `ArtifactDetail`). Items marked † are derivable client-side from data an API already returns, but
only with extra calls or duplicated rules.

1. `level` (the caller's effective level on the artifact) and `is_owner`; `is_page_admin` (`is_user_admin`).
2. `owner_label` (owner name/email; `ArtifactOut` has only `owner_user_id`).
3. `shared_with` as rendered: union of `resource_grants` and `artifact_grants`, Everyone first, per-group `members` count and server-computed `foreign` flag (`_artifact_shared_with`, `shareable_group_ids`). `GET /api/sharing/artifact/{id}` (`ShareStateResponse`) is the closest but has no member counts or `foreign`.
4. `shared_users` (direct grants with name/email/level) for owners — check whether `ShareStateResponse` carries users; otherwise new.
5. `reach` card (`reach_summary_for`): who text/detail, data sentence, account id/name, checks with tones, password badge, inert note.
6. `share_visibility` for the rail chip (`workspace` override, `visibility_for`).
7. `web_editor` (`edit_entry`: state edit/final, route editor/agnes, reason text, `agnes_url`).
8. `ask_url` (chat switch + `chat_enabled` + `user_may_start_chat`) and `fold_url` (manage, not final/trashed, `share_id`, `user_may_start_chat`). `ArtifactOut.chat_available` exists but not the viewer-specific `user_may_start_chat`.
9. `artifact_chat_switch` (instance switch value), `chat_agent_options` (viewer's own agents + "pinned by another editor"), `chat_questions_limits` (`CHAT_QUESTIONS_MAX`, `CHAT_QUESTION_MAX_CHARS`).
10. `author_slides` (slide count from the head HTML; manage only).
11. `decisions_card.can_write` / `suggest_available` / `live_versions` (`GET /api/artifacts/{id}/decisions` returns data; check it exposes `may_manage`; `suggest_available` needs `_summary_ai_available`).
12. `summary_ai_available` (server-side model configured) and `can_edit_summary` (manage or head version author).
13. Head version `summary`, `keywords`, `summary_source` † (`ArtifactDetail` extends `ArtifactHeadSummary`; verify `summary_source` is included), `head_content_system` / `head_design_system` resolved title, version and link (`_head_content_system`, `_head_design_system`).
14. `my_tags` (caller's private labels on this artifact) — `PUT …/tags` returns them but there is no GET for one artifact.
15. `threads_open`, `may_comment`, `comments_scope` † (from `GET …/comments`, but the header meta needs them before the comments load).
16. `data_settings` † (`GET /api/artifacts/{id}/data-settings` exists), `backing_accounts` with `audience_names` and `unreadable_tables` (new), `other_service_accounts` count (admin; new), `remote_tables_available` (new), `cadence_choices` (constant; can live in the client).
17. `viewer_authors` (`approved`, `AUTHORS_GROUP` name, `group_id` for admins).
18. `remind_agent_ref` (reminder agent slug resolved from the stored id; manage only).
19. `reader_menu_items` (keys, groups, labels with brand, hints, checked) — `reader_menu_hidden` is in `ArtifactOut`, but labels/hints/brand wording are server-only (`_READER_MENU_ITEM_META`, `_reader_menu_item_hint`).
20. `external_access` (public link allowed on the instance), `instance_brand_short`, `INSTANCE_NAME`, `look_next`, `artifacts_apps_merged_enabled`, `tags_link_to_list` (`artifact_web_editor` switch), `personal_agent_available`, `detail.redesign` (paper theme) — bootstrap/flags.
21. `versions` with `note`, `base_version`, `reserved_at`, `state` † (`GET /api/artifacts/{id}/versions`, `ArtifactVersionsResponse`; verify fields).
22. `list_href` (sanitised `?return=`) — client can reimplement `_artifact_list_return`.

## Long or important copy

- Hero description: "A self-contained document at a stable link, with numbered versions and comments."
- Reach choices: "Anyone with the link can open it, signed in or not." / "Everyone signed in to {instance} can open it." / "Only you and the people and groups listed above."
- "Public link turned off on this instance — only signed-in people it is shared with can open it. Pick another option to change who can open it."
- Foreign group: "Shared by an admin or a previous owner — you can remove it; only an admin can change its role."
- Contribute: "**Passage comments** — people on the page select text and comment on it." / "**Document comments** — a whole Markdown reply from a person or their assistant, often a complete suggested text. The author folds comments into a new version and marks them addressed."
- Rule hints: "Off: only Commenters and Editors may comment." / "Off: each person sees only their own comments; Editors see all." / "On: the document can offer a send button; the reader confirms every answer, which is stored as a comment."
- Password hint: "Anyone opening the public link enters it first; you and Editors skip it."
- Audience refusal: "The technical account that fetches this artifact's live data may not serve {names}. Remove those grants, ask an admin to widen that account's artifact audience, or switch live data to per-reader (viewer) mode."
- "You can only share with groups you belong to. Remove that group, or ask an admin to share it."
- Tags: "Tags are public: everyone who can open this artifact sees them and can filter the list by them." / "Comma-separated, at most 20 of at most 40 characters. Saved without a new version."
- Labels: "Only you see your labels. Tags, set in the Summary and tags section, are public."
- AI tooltips: "Suggest a summary and tags with the server-side model — you review both before saving" / "No server-side model is configured — an admin sets one in the AI config" / "Draft decisions from what changed in a version — you review before saving"
- Decisions intro: "What was decided about this artifact, by whom and why. Decisions are a record beside the versions: they can be added after it is final, and never change the document."
- Comments (editor): "Readers comment on passages on the review page, or send a document comment (often from their assistant). Fold them into a new version, then mark each addressed in that version." + "Incorporate into a new version opens a chat about this artifact with that request ready to send — the version and the status change are yours to approve there." + "Comments are private to their authors: only Editors see every comment."
- Comments (others): "Only Editors see every comment here; you see your own." / "Comment on a passage on the review page, or write a document comment below — your notes or a complete suggested text, in Markdown." / "Your access lets you read this artifact but not comment on it." / "This artifact is in the trash, so it takes no new comments." / "Only Editors publish new versions."
- Confirms: "The old link stops working immediately — anyone who needs the new one has to be told." / "Every version, blob and comment is deleted. This cannot be undone." / "It stops being reachable at its link until restored." / "Readers see this version until you change it again." / "It stays in the list as dismissed; its author can see that."
- Lifecycle: "Draft — work in progress; you can still change anything. Final — the finished, agreed version; readers see a Final badge." / "Expiry marks the content as out of date; it does not remove access or stop live data."
- For readers intro and slide lines (see For readers section); "Hiding a shortcut does not restrict access through its URL."
- Ask: "A companion chat beside the document, grounded in what the reader sees. Turning it on adds “Ask {brand}” to the reader menu and to this page." / "Optional. A pinned agent lends only its instructions — each reader chats with their own access, never the agent owner’s. Only agents you own are listed." / suggested-questions hint.
- Data mode descriptions (three), "The numbers are fetched with this account's access, not yours or the reader's. An admin manages its access and who it may serve.", "No technical account is available for artifacts yet. Ask an admin to allow a technical account for artifacts — they choose which groups it may serve.", cadence hint "The shortest gap between two data refreshes: readers opening the artifact more often reuse the last result, so a busy artifact never hammers the warehouse.", remote "Allow queries on warehouse tables that are queried live (slower, may incur warehouse cost)".
- Viewer authors: "You're an Admin, so you can always choose this. Other authors need to be in the “{group}” group." / "You can choose this — you're in the “{group}” group." / "Only members of the “{group}” group and Admins can choose this. Ask an admin to add you."
- Security check note: "Each reader's own rows reach this artifact's script, so their data appears only for a version whose author an Admin approved for per-reader data and whose code passed an automatic security check (or that an Admin approved)." and the six state headlines.
- Analytics: "Who opened the artifact and which version is recorded only while this is on, at most once per reader every 15 minutes. Visitors of a public link are counted without a name."
- Webhooks: "Tell a system — or your own agent — when something happens to this artifact. Only you and the other managers see these." / Watch: "Hear about new versions and comments — from your agent, which reads the change and tells you what it means, or at a URL of yours. Only you see this."
- Watcher CTA text and default instruction "When an artifact I watch changes, read the change, tell me in two sentences what changed and whether it affects me."
- Auth header hint: "For receivers that need their own key, for example Authorization: Bearer … Stored encrypted and never shown again."
- Guide: "Shown only once. If you lose it, delete the webhook and create it again." plus the verification paragraph and the Python/Node/Shell snippets (Python snippet is executed by `tests/test_artifacts_web.py`).
- Compare gate: "Open the artifact once to sign in on the reader host, then reopen this comparison." / "This artifact is password-protected. Open it once to unlock it on the reader host, then reopen this comparison." / "A read-only preview: live data and the reader menu load only when a version is opened on its own." / "No artifacts host is configured, so the versions cannot be rendered here."
- Transfer: "The new owner gets full control; you keep your current level."

## Invariants the port must keep (`.claude/rules/artifacts.md`, `docs/artifacts.md#invariants`)

- [x] Data mode/identity/live-data settings only through `PUT /api/artifacts/{id}/data-settings` (`ArtifactsService.set_data_settings`, ART-1); the page never writes the repository (React: `PUT /api/artifacts/{id}/data-settings` only)
- [x] Version actions (pin, delete, summary) only through the existing service-backed endpoints (ART-2) (React: the versions, pin and summary endpoints only)
- [x] Viewer-data release shown from `GET …/code-review`, never decided client-side (ART-3) (React: read from `GET …/code-review`)
- [x] Author HTML only in sandboxed frames from the reader host (`sandbox="allow-scripts"`, no `allow-same-origin`, embed codes) (ART-4) (React: `CompareDialog` frames use `sandbox="allow-scripts"` from the reader host)
- [x] No write path from author content; comments are posted by this main-origin page under the user's session (ART-5) (React: comments posted by the main-origin page through the API)
