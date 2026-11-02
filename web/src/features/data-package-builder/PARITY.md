# /admin/data-packages/new feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja builder
(`components/package_drawer.js`, removed in 8e86f26be8). Applies decision D10 and is tracked in
keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] Table picker foot "Can't find the table you need?": Register a table (`/admin/tables`) and Connect a source ("Your draft is kept while you do it.") — `pdw-pickfoot` (React: `TablePicker` footer; Connect only while creating, where a draft is kept; audit row U4)
- [x] Create-mode draft parked for the connect detour in `agnes_pkg_builder_draft_v1` (reason `connect`; fields, tables, conversation, the registry's table ids), restored on the way back with the tables registered on the trip already ticked and a "Back in your package…" note, discarded once restored and after Create — `persistDraft`, `readDraft`, `applyDraft`, `discardDraft` (React: `storedDraft.ts`, `usePackageBuilder`; audit row U4)
