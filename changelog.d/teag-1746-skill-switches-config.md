### Internal

- **Session analysis: skill proposals and skill apply are permanent admin settings.** `session_analysis_skill_proposals` and `session_analysis_skill_apply` are now configuration switches rather than rollout switches, so the weekly lifecycle check no longer counts them toward going stale. Their defaults, settings and behaviour are unchanged: skill proposals spend one AI call per finding, and an approved skill is published to the Store.
