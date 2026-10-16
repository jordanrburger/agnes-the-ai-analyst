group "Runtime" {
    spaShell = component "SPA runtime and typed API client" "Browser entry that reads the bootstrap JSON from the server-rendered shell, builds the file-route tree and one openapi-fetch client typed from the OpenAPI snapshot. web/pages is the single source of truth for which paths are React, and the bootstrap JSON is the only server-to-client channel." "React, TanStack Router, openapi-fetch"
    spaPatterns = component "Page patterns" "Shared page building blocks (index, detail and form pages, dialogs, facet filters, state views, section tabs). Pages compose these instead of bespoke layouts, and styling uses --ds-* tokens only." "React"
}

group "Pages" {
    spaWallet = component "Wallet pages" "The /wallet route family (overview, purchases, allowances, mandates, merchants, notices, access, reconciliation, settings) with typed clients for the /api/v1/wallet and /api/v1/wallet/finance endpoints its pages use, and the wallet UI kit." "React"
    spaAdminData = component "Admin pages for data, sources, agents and tokens" "React pages for sync, data packages, datasource credentials, semantic sources, MCP sources and tool grants, database state, agents, live chat sessions and tokens. Admin gating is server-side; the page only renders." "React"
    spaAdminStore = component "Admin pages for the store and marketplaces" "React pages for store moderation, submissions and lint, studio domains and authoring suggestions, marketplaces, contributed skills and knowledge digests." "React"
    spaCatalog = component "Catalog, connections and docs pages" "Catalog table, package and recipe detail, semantic-layer objects, MCP connection detail and personal connections, MCP connect, advanced setup, in-app documentation, marketplace guides and the hosted data-apps index." "React"
    spaArtifacts = component "Artifacts pages" "Artifacts list, filters, preview and access requests, design- and content-system pages, and the deck-preview island the Jinja chat page mounts. An island entry must also be a Vite rollup input." "React"
    spaImprovement = component "Improvement page" "The /admin/improvement route family where admins and memory curators work the Improvement Loop: proposal review with evidence, check results and edit-then-approve, memory items with their revisions, evidence, checks and usage, conflicts, and for admins source gaps, moving a semantic proposal to memory and open knowledge questions. Access and every decision are enforced by the API; the page only hides the admin-only tabs from curators." "React"
    spaPersonal = component "Personal pages" "The caller's agent memories, issue reports (reused by /admin/issues), the notification inbox, agent schedules and runs, and the personal artifact agent page with its digests." "React"
}
