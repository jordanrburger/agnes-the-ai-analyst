### Added
- **A correction can reach memory in minutes, not hours (Brain fast path, off by default).** With
  `brain_fast_path` on, each new message a person writes in web chat, Slack, Telegram or the agent API,
  and in Claude Code or Codex telemetry, is scored on the server by a small classifier: did the person
  just correct Agnes or teach a fact? It uses the built-in multilingual embedding model and makes no
  model call. A conversation with a message above the cutoff is analysed at once instead of after the
  quiet period, its signals are proposed and checked at once, and session analysis still decides
  whether there is a fact; approval rules do not change. `corporate_memory_v2.fast_path_catch_target`
  (default 0.9) sets the share of corrections to catch. Memory loop health (`agnes admin memory
  pipeline`, `GET /api/memory/pipeline`) gains a `fast_path` section: the catch rate per corpus and
  language, how often an early analysis found something, what the early and the later full analysis
  each found, minutes to analysis and proposal, cost, and what other catch targets would have done.
  Needs `session_analysis` and `corporate_memory_v2` on and a Postgres-backed instance. Retrain the
  classifier with `scripts/train_fast_path_head.py`.

### Fixed
- **Memory improvement runs no longer spend their whole budget embedding.** Each run embedded every memory
  item and rejected proposal again to find related candidates; with the default bge-m3 model on the CPU this
  took about four minutes on a test instance, so the hourly run often stopped before it handled any
  conversation. Candidate vectors are now kept in the worker process (up to 10,000), and a run after the
  first one takes seconds.
- **A requested memory check no longer waits for the next 10-minute tick when another check run is in
  progress.** It tries again every 30 seconds, for up to 13 minutes.
