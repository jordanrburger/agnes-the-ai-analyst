### Changed
- **MCP `tools/list` no longer ships tools the caller cannot use.** The 20
  `admin_*` foundation tools are hidden from a non-admin caller (their
  invocation was already gated — this closes the same *visibility* gap the
  passthrough grant filter closes), and the feature-switch filter now covers
  the data-app family (`data_apps.enabled`) and the agent-profile family
  (`agent_profiles.enabled`) alongside the fact tools it already covered. On a
  default instance (facts and data apps off) a non-admin's listing drops from
  125 tools / ~13.3k tokens to 79 tools / ~8.0k — about 5.4k tokens off every
  chat turn. Hidden, never unregistered: a hidden tool that is called anyway
  still answers with its own gate's verdict, and the filter fails closed — an
  error resolving the caller's authority hides the family rather than
  exposing it.
