cli = container "agnes CLI" "pull, query, snapshot, push, stack, agent, chat, admin and the stdio MCP server. scope=auto runs locally or on the server and says which on stderr." "Python" {
    !include ../l3/cli/components.dsl
}

localAnalytics = container "Local analytics" "DuckDB views over pulled parquet, snapshots of remote tables and pulled knowledge packages. A query that lands here costs nothing." "DuckDB, Parquet" {
    tags "Datastore"
}

claudeCode = container "Claude Code workspace" "The stack materialized: skills, data, memory rules and CLAUDE.md, converged by hooks the CLI writes." "Claude Code"

codex = container "Codex workspace" "The second agent client the CLI converges: config.toml with Agnes's MCP entry and OTLP exporter, a hooks plugin and stack plugins." "OpenAI Codex CLI"

grokBot = container "Grok Bot computer" "The cloud computer a Grok Bot works on. It reads skills only from its own skill folder, which the CLI fills with the skills of the person's marketplace plugins when the grok_bot_skills switch is on." "Grok Bot"
