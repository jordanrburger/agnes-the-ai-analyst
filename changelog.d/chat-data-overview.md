### Added
- **Chat on the `kai-agent` provider can start a conversation already knowing
  the caller's data.** With the new switch `features.chat_data_overview` on
  (off by default, `/admin/server-config`), the workspace carries
  `.claude/rules/agnes_data.md` — the tables the caller can query, the ones
  they use most first with their columns, and the metrics with their SQL —
  plus the semantic-model files under `semantic/<slug>/`, and the agent is
  told to plan from them instead of calling `catalog`, `schema` and
  `metrics_list` at the start of every conversation. The order comes from the
  caller's own query history over the last 90 days; someone with no history
  gets the instance's most-used tables among those they can access. Built
  through the same access checks as the tools, capped at 24 000 characters,
  and only for a plain solo session. Off: nothing changes.
  A caller who can read a semantic model but no table still gets that model.
  A metric with notes or a validation rule is listed without SQL, so the
  agent reads its full definition with `metric_get`. A table, column or
  metric description that reads like an instruction to the agent is left
  out and replaced with a short note. Explained for users in "What the chat
  knows about your data".
