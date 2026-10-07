### Fixed
- **The kai-agent turn engine's logs now reach Cloud Logging on a VM that ships
  its container logs there.** The engine, its migrator and its Postgres stayed
  on Docker's local `json-file` driver, so every engine recreate erased the
  only record of why a chat turn was cut off. The startup script now gives
  them the same `fluentd` driver as the rest of the stack whenever the Cloud
  Logging overlay is armed. See `docs/gcp-logging.md`.
