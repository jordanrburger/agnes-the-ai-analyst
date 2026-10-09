model {

    !impliedRelationships false

    analyst = person "Data analyst" "Pulls governed parquet to a laptop, works in Claude Code or Codex, publishes what they learn back as corporate memory and artifacts."
    businessUser = person "Business user" "Asks questions in web chat, Slack or by phone; reads artifacts, opens hosted data apps and gets notifications in Telegram."
    administrator = person "Administrator" "Registers sources and tables, grants access, sets models and budgets, reviews the audit trail."

    !include external-systems.dsl

    agnes = softwareSystem "Agnes" "Source-available, self-hosted AI harness: governed data access, agent profiles with a public agent API, skills marketplace, corporate memory, artifacts, hosted data apps and agent surfaces. One image and one entry point; AGNES_ROLE selects which planes a process runs, and all (the default) runs every role in one process." {
        !include ../l2/containers.dsl
    }

    workstation = softwareSystem "Analyst workstation" "The analyst's own machine, converged by agent-client hooks rather than managed: SessionStart runs agnes update, SessionEnd runs agnes push." {
        !include ../l2/workstation.dsl
    }

    !include relationships.dsl
    !include ../l3/api/relationships.dsl
    !include ../l3/gateway/relationships.dsl
    !include ../l3/worker/relationships.dsl
    !include ../l3/cli/relationships.dsl
    !include ../l3/spa/relationships.dsl

}
