### Fixed
- **Workspace exports prepared before 2026-11-04 install again.** `scripts/ops/prepare_chat_runtime.py --install-prepared`
  refused every non-empty chat export written before the conversation transcript gained its steering wording,
  with "Exported conversation history changed; prepare a fresh export". The check now also accepts the transcript
  wording those exports were hashed with; every other integrity check is unchanged.
