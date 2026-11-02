# /library/{slug} feature parity: Jinja → React

The checklist for flipping the collection page (TEAG-1050, keboola/agnes-the-ai-analyst#3132). Each row
names a control, state or message of `app/web/templates/library_detail.html` (or the route
`library_detail` / `library_graph_section` in `app/web/router.py`, or a script it loads). `[x]` means the
React head covers it; a deliberate difference says "(decided: …)".

## Route and access

- [x] Missing collection and one the caller cannot open both answer 404 `collection_not_found` — `readable_collection_by_slug`, entity `collection_by_slug`
- [x] A restricted principal (agent or co-session token) gets the same 404 — `_refuse_restricted_principal`
- [x] Browser title "{name} — Library — {instance}" — `block title`
- [x] Back link from the server (`detail_back: collection` → Library), never hardcoded in the page — `_back`

## Header

- [x] Type word "Collection", or "File" for a one-file collection — `type_label` (decided: drawn as the header eyebrow)
- [x] Title is the collection name, else the single file's name — `_title`
- [x] Description, else "One file in your library…" / "The files in this collection…" — `_desc`
- [x] Meta line "N files", or "{filename} · {size}" for one file — `_meta`
- [x] Ask Agnes → `/chat?q=Search the {title} {noun} and answer from its files.`, only when the user can chat — `detail.ask_agnes`

## Files

- [x] Search files by name (and folder path), submitted as `?q=`; the result is a shareable URL — `.files-search`
- [x] Status filter "All statuses (N)" plus each status with its count, changes on select — `select[name=status]` (decided: design-system `Select`)
- [x] "N of M files matches “q” with status s." with Clear — `.files-search__note`
- [x] SharePoint folder link that is not reindexable: "This SharePoint link is not a folder…" — `folder_link_refused`
- [x] Empty: "No files match this search." / "No files yet — drop some below." — `detail.empty`
- [x] Row: kind icon (table, image, document), name links to `/library/{slug}/f/{id}` — `.file__icon`, `.file__name`
- [x] Plain click previews the file in place; Cmd/Ctrl/middle click opens the file page — `file_preview.js` (decided: the chat's `FilePreviewDialog`, which reads the same preview endpoint)
- [x] Meta: type, "archive · N files · M indexed", "{type} · from archive" — `.file__meta`
- [x] Folder path, each segment a link that narrows the list to that folder (`?q=` prefix); the trailing filename is dropped — `.file__meta--path`
- [x] Reason for rejected / needs review; note for indexed / pending — `.file__reason`
- [x] Status mark: Indexed ready, Pending/Processing running, Rejected failed, Needs review needs you — `ds.status_mark`
- [x] Download link when the file is stored — `.file__dl`
- [x] Re-ingest for callers who may edit the collection (`can_edit`) on rejected, needs review and indexed files — `[data-reingest]` (decided: a toast reports the outcome, mutation-feedback principle)
- [x] Delete a file for callers who may edit the collection (`can_edit`) on a collection no source manages, confirmed "Delete “name”?" / "It stops being searchable immediately…" — `[data-delete-file]` (decided: `ConfirmAction` and a toast instead of a reload)
- [x] Pager, 25 per page, keeping the search — `detail.pager` (decided: the shared `Pager` pattern)

## In the documents (search band 2)

- [x] Only with a search; "In the documents" and the whole-word note — `#content-search`
- [x] "Searching document contents…", the error, "No document contents matched “q”." with the hint — `library_content_search.js`
- [x] "Shorten your query to 2,000 characters…" — `library_content_search.js`
- [x] Lexical-only note — `library_content_search.js`
- [x] Hit: file name linking to its page, "name match", snippet clipped at 220 characters — `resultRow`

## Facts

- [x] Only when the knowledge graph is on and the caller can read facts here; loads after the page — `facts_lazy_url`, `library_graph_section`
- [x] Type counts ("3 people"), each fact with type, name, claims and quotes, "corrected by an admin" — `library_graph_section.html`
- [x] Conflicts under the fact with every value and its document and date — `.fact-conflict` (decided: a needs-you status line instead of a warning icon, D32)
- [x] Facts pager, 20 per page — `detail.pager`
- [x] Review items: single-valued conflicts and possible duplicates — `.facts-review`

## Add files

- [x] Drop zone only for callers who may edit the collection (`can_edit`), "Drop files here or click to choose", "PDF, Office, CSV/Excel, images — indexed automatically", Upload — `#lib-drop` (decided: design-system `FileUpload`; a toast reports the outcome)
- [x] One file: "Adding more files turns this file into a collection…" — `_single`
- [x] Source-managed: "Content here is managed by the {name} source connection…" instead of the drop zone — `source_managed_by`
- [x] Admins: "In SharePoint, this folder is visible to: …" — `sharepoint_permissions_visible_to`

## Folder reindex

- [x] "Reindex folder “path”", "Files up to date as of …" / "Never synced" — `#folder-reindex` (decided: the time is a `Timestamp`, D28)
- [x] A large folder asks first with the size message and "Reindex anyway" — `#folder-reindex-confirm` (decided: `ConfirmAction`)
- [x] Queued / Indexing… / Waiting for a permission check / Done, polled every 2 s; the refusal words — folder reindex script
- [x] An active job resumes polling on load — `data-active-job`

## Rail

- [x] About this {noun} when there is a description — `side_open('About this …')`
- [x] Files (or "None yet"), Source, Searchable "x of n" (ready only when all are indexed), Created — `_rows`
- [x] Owner — `detail.owner`
- [x] Sharing with its note; the chip opens the share dialog for owner and admins, named "Sharing: … Change who can see {title}." — `detail.side_sharing` (decided: the shared `AccessCell` and `ShareDialog`, D46 words)
- [x] How this is used — `side_open('How this is used')`
- [x] Manage this {noun}: Edit details (not for a source-managed collection), Delete {noun} — `_manage_actions`
- [x] Edit details: name (255), description (2000), the hints, saves only what changed, server error shown — `#lib-edit-form` (decided: a dialog instead of an inline section)
- [x] Delete collection: "Delete “title”?" / "It holds N files…", then back to `/library` — `[data-delete-collection]` (decided: `ConfirmAction`)
- [x] Classic (blue) theme without a rail: sharing and manage actions — `not detail.redesign` (decided: React draws the rail in every theme, so the same controls are reachable there)

## Both looks

- [x] The page renders the same in the classic and new look; only the shell chrome differs — base template
