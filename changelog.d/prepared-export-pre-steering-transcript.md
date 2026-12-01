### Fixed
- **Chat workspace exports prepared before 2026-11-04 install again.**
  `python scripts/ops/prepare_chat_runtime.py --background --install-prepared` refused an export whose stored digest
  matched only the conversation transcript as it was worded before 2026-11-04, with "Exported conversation history
  changed; prepare a fresh export". Such an export now passes the history check when its recorded history boundary
  still matches the conversation. Every other integrity check is unchanged.
