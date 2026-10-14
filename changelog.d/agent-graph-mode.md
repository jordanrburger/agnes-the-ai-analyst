### Added
- Agent profiles have a graph mode. Set it to `none` (`agnes agent create|update --graph-mode none`, or `graph_mode` in the agent API) to keep one agent from using the knowledge graph's tools and instructions while the instance keeps the graph on for everyone else. A knowledge graph call made under that agent's credential is refused with `403 graph_disabled_for_agent`.
