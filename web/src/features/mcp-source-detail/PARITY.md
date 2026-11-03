# /admin/mcp-sources/{id} feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja builder
(`mcp_builder.js`, removed in 13367644b4). Applies decision D10 and is tracked in
keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] "Apps this server lists" on a source whose registered tools include an app lister (`listerTools` / `hasLister`, the panel from `linked_apps_panel.js`): the source detail shows the section and links to `/admin/linked-apps?source=<id>`, where the same panel already lives in React, instead of rebuilding it here (React: `linkedAppsSection` in `sections.tsx`, lister ranking shared from `linked-apps/lister.ts`; audit row U8)
