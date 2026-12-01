### Fixed
- **Chat workspace exports prepared before 2026-11-04 install again.**
  `python scripts/ops/prepare_chat_runtime.py --background --install-prepared` now accepts an export with a
  matching history boundary whose stored digest reproduces the conversation transcript as it was worded before
  2026-11-04. Such exports used to fail with "Exported conversation history changed; prepare a fresh export".
  Every other integrity check is unchanged.
