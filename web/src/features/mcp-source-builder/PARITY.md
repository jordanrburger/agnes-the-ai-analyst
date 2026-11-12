# /admin/mcp-sources/new feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja builder
(`components/mcp_builder.js`, removed in 13367644b4). Applies decision D10 and is tracked in
keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] Create-mode draft in `agnes_mcp_builder_draft_v1` (connection, tools and their curation, groups, conversation and the id of a partly saved source; never the secret, and a draft whose bearer token was pasted needs a new connection check), saved on every change, restored on load so a reload keeps a half-built source, discarded once the source is registered; an edit never writes it — `persistDraft`, `restoreDraft`, `discardDraft` (React: `storedDraft.ts`, `/admin/mcp-sources/new` route; audit row U9)
