### Fixed
- **Chat workspace exports prepared before 2026-11-04 install again.** For exports with a recorded history boundary,
  `python scripts/ops/prepare_chat_runtime.py --background --install-prepared` now accepts a transcript digest that
  matches only the pre-2026-11-04 rendering, instead of refusing it with "Exported conversation history changed;
  prepare a fresh export". All other checks still apply, including the refusal when a non-user message followed the
  export.
