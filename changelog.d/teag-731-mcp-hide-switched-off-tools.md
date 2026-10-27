### Fixed
- **MCP no longer lists tools whose feature is switched off.** While metric
  governance (`features.metric_governance_enabled`) is off, `tools/list` hides
  `certified_queries_list`, `certified_query_get`,
  `certification_request_suggest`, `certification_request_file` and
  `certification_request_list`. While Artifacts (`artifacts.enabled`) or the
  personal artifact agent (`features.personal_artifact_agent_enabled`) is off,
  it hides the eight `personal_agent_*` tools, `artifact_follow_list`,
  `artifact_follow_add`, `artifact_follow_remove` and `artifact_events`. While
  Artifacts is off, it also hides the `workflow_*` tools. Every call to these
  tools already answered `feature_disabled`, `artifacts_disabled` or
  `personal_artifact_agent_disabled`, so agents were offered tools that could
  only fail.
