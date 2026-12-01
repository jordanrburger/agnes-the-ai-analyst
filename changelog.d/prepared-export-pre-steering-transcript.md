### Fixed
- **Chat workspace exports prepared before 2026-11-04 install again.**
  `python scripts/ops/prepare_chat_runtime.py --background --install-prepared` refused every export that records
  its history boundary and whose non-empty conversation transcript was hashed before the transcript gained its steering
  wording, with "Exported conversation history changed; prepare a fresh export". The check now also accepts the
  transcript wording those exports were hashed with, as long as the recorded history boundary still matches the
  conversation; every other integrity check is unchanged.
