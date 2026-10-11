### Added
- **How long a chat turn takes to start is now measured.** `/metrics` exposes
  two histograms, `agnes_chat_first_token_seconds` (turn opened to the first
  token of the answer) and `agnes_chat_model_start_seconds` (turn opened to the
  model starting to think, kai-agent engine only), labelled by `engine`,
  `surface` and `turn` (`first` / `subsequent`), so a cold first turn can be
  told apart from a warm one. See `docs/observability.md` → *Key series*.
- **The Terraform module ships those histograms to Datadog.** With
  `enable_datadog` on, the host agent scrapes the app container's `/metrics`
  through an OpenMetrics check found by Autodiscovery (the `app` service in
  `docker-compose.yml` now carries the inert label
  `com.datadoghq.ad.check.id: agnes-app`) and keeps only the two
  chat series, as `agnes.chat.first_token_seconds` and
  `agnes.chat.model_start_seconds` distributions.
