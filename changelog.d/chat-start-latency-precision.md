### Changed
- **Chat start latency is recorded more precisely.** The
  `agnes_chat_first_token_seconds` and `agnes_chat_model_start_seconds`
  histograms use finer buckets (1–5 s apart up to 30 s), and the Terraform
  module's Datadog check also ships their `.sum` and `.count`, so the mean is
  exact.

### Added
- **Every chat turn that answers logs its start latency.** One JSON log line per
  turn, written at its first token and rounded to the millisecond,
  `event: chat_turn_start_latency`, carries `first_token_seconds`,
  `model_start_seconds`, `engine`, `surface`, `turn`, `session_id` and
  `turn_id`. See `docs/observability.md` → *Key series*.
