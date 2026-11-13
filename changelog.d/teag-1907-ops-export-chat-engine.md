### Added
- The ops export says which chat engine an instance runs and how each chat turn used the model. `turn_outcomes_recent`
  (and `agnes_ops_turn_outcomes_recent`) now carry the turn's model (`mixed` when its calls asked for more than one)
  and its input, output, cache-read and cache-write tokens next to the cost. A new snapshot table `instance_chat`
  sends one row per run: the chat engine (`harness`), the chat `provider`, the `llm_provider`, the per-person daily
  spend cap in USD, the messages-per-hour limit and whether the Copilot engine is on. Settings and counts only; no
  key, account or text. The destination tables need the new columns and the new table before the first push that
  carries them: a destination without `instance_chat` reads `missing` in `export_status`.
