### Changed
- **Chat start latency is recorded more precisely.** The
  `agnes_chat_first_token_seconds` and `agnes_chat_model_start_seconds`
  histograms use finer buckets (1–5 s apart up to 30 s), and the Datadog check
  also ships their `.sum` and `.count`, so the mean is exact.
- **The Datadog check for those histograms now ships with the app image.** It
  is defined by a `com.datadoghq.ad.checks` label on the `app` service in
  `docker-compose.yml` (replacing the `com.datadoghq.ad.check.id` label), so it
  follows every auto-upgrade. The Terraform module no longer installs
  `conf.d/openmetrics.yaml`; a VM that still has it from `infra-v1.45.0` keeps
  an inert copy that matches no container.

### Added
- **Every chat turn that answers logs its start latency.** One JSON log line per
  turn, written at its first token and rounded to the millisecond,
  `event: chat_turn_start_latency`, carries `first_token_seconds`,
  `model_start_seconds`, `engine`, `surface`, `turn`, `session_id` and
  `turn_id`. See `docs/observability.md` → *Key series*.
