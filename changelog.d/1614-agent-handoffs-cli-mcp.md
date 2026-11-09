### Added

- Handoff chains from the CLI and Claude: `agnes agent handoff list|chains|show|stop|allow|deny`, and the MCP tools `agent_handoff_chains_list`, `agent_handoff_chain_get`, `agent_handoff_chain_stop` and `agent_handoff_deny` for a person's own connector. Behind the new `agent_surface_parity` switch, which also lets the chain reads, stop and deny accept the person's CLI login token and Claude connector. Allowing a handoff still needs a web session or a full-surface personal token, and agent runs can do none of it.
