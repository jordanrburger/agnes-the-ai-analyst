# /library/{slug}/f/{file_id} feature parity: Jinja → React

Checklist for flipping the file page (TEAG-1052, keboola/agnes-the-ai-analyst#3132). Rows name a control,
state or message of `app/web/templates/library_file_detail.html`, `library_file_graph_section.html` or the
routes `library_file_detail` / `library_file_graph_section`. `[x]` = covered by the React head;
"(decided: …)" marks a deliberate difference.

## Route and access

- [x] 404 `file_not_found` for a missing file, a file of another collection, and one the caller cannot open through its collection or its own share — `_resolve_library_file`, entity `collection_file`
- [x] Restricted principals get the same 404 — `_refuse_restricted_principal`
- [x] Browser title "{filename} — {collection} — {instance}" — `block title`

## Header

- [x] Type word "File", filename title, "One file in the {collection} collection, with its own sharing." — `detail.hero`
- [x] Meta: "{TYPE} · {size}" and "Added {date}" — `_meta`
- [x] Trail: Library (`detail_back('files')` + `open={collection id}`) and the collection; the back arrow on the Library with `?from=library`, else on the collection — `_crumbs` (decided: `PageHeader` grew a `crumbs` slot after `back`)
- [x] Preview opens the file preview — `#lfd-preview-btn` (decided: the chat's `FilePreviewDialog`, same endpoint)
- [x] Download / "Download Markdown copy" for a SharePoint file, only when stored — `#lfd-download-btn`
- [x] Open in source when the source link is known — `#lfd-source-btn` (decided: in the ⋯ menu, D22)
- [x] Publish for html/htm/md/markdown when artifacts are on — `#lfd-publish-btn` (decided: ⋯ menu, D22)
- [x] Ask Agnes → `/chat?q=Tell me what is in {file} from the {collection} collection.` — `detail.ask_agnes` (decided: ⋯ menu, D22)
- [x] Delete file for callers who may edit the collection (`can_edit`) on a collection no source manages — `data-delete-file` (decided: ⋯ menu as on the twin's redesign path, `ConfirmAction`)

## Publish dialog

- [x] "Publish", "Creates an Artifact at a stable link.", Title (prefilled with the filename), Visibility (Instance default / Instance / Public only while public links are allowed), Design system (only systems with a version, `id@version`) — publish script
- [x] Success toast "Published — {link}" and the link copied; the server's message on failure — publish script (decided: `DialogShell`, toast instead of `alertModal`)

## Main column

- [x] How sharing works here, linking the collection — `section_open('How sharing works here')`
- [x] Indexing prose for indexed, rejected, needs review (and "re-ingesting will not help"), pending — `section_open('Indexing')`
- [x] Knowledge graph card only when the graph is on and has something to say; loads after the page — `facts_lazy_url`
- [x] Graph: "Read from this file on …", groups with counts, attributes inline, "corrected by an admin", quotes behind the row, "differs elsewhere" with document links, "Show N more", relationships, the limit line, and the non-extracted states with "Reason recorded" for admins — `library_file_graph_section.html` (decided: rows are `ListRow`s that expand to their quotes)

## Rail

- [x] Format, Size, Indexing status mark, Added — `side_rows` (decided: Added is a `Timestamp`, D28)
- [x] Sharing chip is the control for owner/admin, the dialog notes the file is shared on its own — `side_sharing` (decided: `AccessCell` + `ShareDialog`)
- [x] In this collection: the collection, linked, with its kind — `detail.related` (decided: `RelatedList`)
- [x] Classic (blue) theme Details/Sharing/Manage cards — `not detail.redesign` (decided: React draws the rail in every theme)

## Both looks

- [x] Same page in the classic and new look; only the shell chrome differs
