views {

    systemContext agnes "agnes-c4-context" "Who uses Agnes, and what Agnes talks to." {
        include *
        autoLayout
    }

    container agnes "agnes-c4-container" "The separately runnable pieces, where state lives, and the analyst workstation." {
        include *
        include cli localAnalytics claudeCode codex grokBot
        exclude "element.tag==Vendor"
        autoLayout tb
    }

    component api "agnes-c4-component-app" "Inside role: api — how a request becomes an authorized read." {
        include apiWeb apiMcp apiCatalog apiManifest apiQuery apiSqlGate apiPolicies apiRemoteEngines
        include apiAuthProviders apiPatResolver apiAccess apiGrants apiAudit apiRepoFactory apiRepositories
        include entra googleWorkspace oidcIdp bigquery databricks snowflake objectStore
        include analytics extracts appState
        autoLayout tb
    }

    component worker "agnes-c4-component-data" "Inside role: worker — the data path and the document path, sharing one job runtime." {
        include wkRuntime wkKeboola wkBigQuery wkDatabricks wkSnowflake wkOrchestrator wkExtractContract wkMirror
        include wkCrawler wkConvert wkAnonymize wkFacts wkLlmClient
        include keboola bigquery databricks snowflake sharepoint anthropic vertex objectStore
        include extracts analytics appState
        autoLayout tb
    }

    component gateway "agnes-c4-component-agent" "Inside role: gateway — one agent turn, from the session API through ChatManager to its foreground executor, sandbox or kai-agent engine." {
        include gwChatApi gwAgentSessions gwChatManager gwRouting gwReplay gwProvider gwCopilotForeground gwWorkspace gwAgentRuns gwTurnHandoff gwArtifacts
        include api appsRunner kaiAgent sandbox copilotForeground egressProxy coordination appState stateDisk objectStore anthropic vertex
        autoLayout tb
    }

    styles {
        element "Person" {
            shape Person
            background #1168bd
            color #ffffff
        }
        element "Software System" {
            background #1168bd
            color #ffffff
        }
        element "Container" {
            background #438dd5
            color #ffffff
        }
        element "Component" {
            background #85bbf0
            color #000000
        }

        element "Infrastructure" {
            background #444444
            color #ffffff
        }
        element "Datastore" {
            shape Cylinder
            background #4a6fa5
            color #ffffff
        }
        element "Ephemeral" {
            background #6a1b9a
            color #ffffff
            border dashed
        }

        element "Vendor" {
            background #1a5c33
            color #ffffff
        }
        element "Identity" {
            background #6d4c41
            color #ffffff
        }
        element "Storage" {
            background #2e7d32
            color #ffffff
        }
        element "Messaging" {
            background #b91c5c
            color #ffffff
        }
        element "AI" {
            background #6a1b9a
            color #ffffff
        }
        element "CloudProvider" {
            background #37474f
            color #ffffff
            border dashed
        }
    }

}
