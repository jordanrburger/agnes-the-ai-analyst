group "Runtime" {
    spaShell = component "SPA runtime and typed API client" "Browser entry that reads the bootstrap JSON from the server-rendered shell, builds the file-route tree and one openapi-fetch client typed from the OpenAPI snapshot. web/spa-routes.json is the single source of truth for which paths are React, and the bootstrap JSON is the only server-to-client channel." "React, TanStack Router, openapi-fetch" {
        properties {
            "code" "web/src/main.tsx web/src/bootstrap.ts web/src/router.ts web/src/routePattern.ts web/src/routeTree.gen.ts web/src/routes/__root.tsx web/src/api/** web/src/components/** web/src/styles.css web/src/theme/** web/src/build-plugins/** web/spa-routes.json web/mirrors.json web/vite.config.ts web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml web/tsconfig.json web/eslint.config.js web/.prettierrc web/.prettierignore web/.gitignore"
        }
    }
    spaPatterns = component "Page patterns" "Shared page building blocks (index, detail and form pages, dialogs, facet filters, state views, section tabs). Pages compose these instead of bespoke layouts, and styling uses --ds-* tokens only." "React" {
        properties {
            "code" "web/src/patterns/**"
        }
    }
}

group "Pages" {
    spaWallet = component "Wallet pages" "The /wallet route family (overview, purchases, allowances, mandates, merchants, notices, access, reconciliation, settings) with typed clients for the /api/v1/wallet and /api/v1/wallet/finance endpoints its pages use, and the wallet UI kit." "React" {
        properties {
            "code" "web/src/features/wallet/api/** web/src/features/wallet/shell/** web/src/features/wallet/ui/** web/src/features/wallet/testing/** web/src/features/wallet/assist/** web/src/features/wallet/format.ts web/src/features/wallet/access/** web/src/features/wallet/allowances/** web/src/features/wallet/detail/** web/src/features/wallet/mandates/** web/src/features/wallet/merchants/** web/src/features/wallet/notices/** web/src/features/wallet/overview/** web/src/features/wallet/purchase-detail/** web/src/features/wallet/purchases/** web/src/features/wallet/reconciliation/** web/src/features/wallet/settings/** web/src/routes/wallet/**"
        }
    }
    spaAdminData = component "Admin pages for data, sources, agents and tokens" "React pages for sync, data packages, datasource credentials, semantic sources, MCP sources and tool grants, database state, agents, live chat sessions and tokens. Admin gating is server-side; the page only renders." "React" {
        properties {
            "code" "web/src/features/admin-*/** web/src/features/data-package*/** web/src/features/datasource-credentials/** web/src/features/semantic-sources/** web/src/features/sync/** web/src/features/mcp-sources/** web/src/features/mcp-tool-grants/** web/src/features/tokens/** web/src/routes/admin/agents.tsx web/src/routes/admin/chat.tsx web/src/routes/admin/database.tsx web/src/routes/admin/data-packages/** web/src/routes/admin/datasource-credentials.tsx web/src/routes/admin/semantic-sources.tsx web/src/routes/admin/sync.tsx web/src/routes/admin/mcp-sources.tsx web/src/routes/admin/mcp-tools/** web/src/routes/admin/tokens.tsx"
        }
    }
    spaAdminStore = component "Admin pages for the store and marketplaces" "React pages for store moderation, submissions and lint, studio domains and authoring suggestions, marketplaces, contributed skills and knowledge digests." "React" {
        properties {
            "code" "web/src/features/store-lint/** web/src/features/store-moderation/** web/src/features/store-submission*/** web/src/features/studio*/** web/src/features/marketplaces/** web/src/features/contribute-skill/** web/src/features/knowledge-digests/** web/src/routes/admin/store/** web/src/routes/admin/studio/** web/src/routes/admin/marketplaces.tsx web/src/routes/admin/contribute-skill.tsx web/src/routes/admin/knowledge-digests.tsx"
        }
    }
    spaCatalog = component "Catalog, connections and docs pages" "Catalog table, package and recipe detail, semantic-layer objects, MCP connection detail and personal connections, MCP connect, advanced setup, in-app documentation, marketplace guides and the hosted data-apps index." "React" {
        properties {
            "code" "web/src/features/catalog-*/** web/src/features/semantic-object-detail/** web/src/features/connection-detail/** web/src/features/my-connections/** web/src/features/mcp-connect/** web/src/features/setup-advanced/** web/src/features/documentation/** web/src/features/marketplace-guide/** web/src/features/store-examples/** web/src/features/data-app*/** web/src/routes/catalog/** web/src/routes/semantic-layer/** web/src/routes/connections/** web/src/routes/me/connections.tsx web/src/routes/mcp-connect.tsx web/src/routes/setup-advanced.tsx web/src/routes/documentation/** web/src/routes/marketplace/** web/src/routes/store/** web/src/routes/apps/**"
        }
    }
    spaArtifacts = component "Artifacts pages" "Artifacts list, filters, preview and access requests, design- and content-system pages, and the deck-preview island the Jinja chat page mounts. An island entry must also be a Vite rollup input." "React" {
        properties {
            "code" "web/src/features/artifact*/** web/src/islands/** web/src/routes/artifacts*.tsx web/src/routes/artifacts/**"
        }
    }
    spaPersonal = component "Personal pages" "The caller's agent memories and memory mining, issue reports (reused by /admin/issues), the notification inbox and agent schedules and runs." "React" {
        properties {
            "code" "web/src/features/user-memory/** web/src/features/memory-mining/** web/src/features/notifications/** web/src/features/issues/** web/src/features/agent-schedules/** web/src/routes/me/issues.tsx web/src/routes/me/memories.tsx web/src/routes/me/memory-mining.tsx web/src/routes/notifications.tsx web/src/routes/agents/** web/src/routes/admin/issues.tsx"
        }
    }
}
