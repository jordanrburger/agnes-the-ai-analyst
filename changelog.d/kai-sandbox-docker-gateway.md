### Added
- **kai-agent provider: chat sandboxes can run as local Docker containers instead of E2B.**
  The apps-runner sidecar now serves an E2B-wire-compatible gateway at `/e2b/*`
  (`services/apps_runner/kai_sandbox_gateway.py`) — the same contract Keboola's
  Kubernetes sandbox gateway speaks, so the unmodified engine (a build at or after
  keboola/ui#8516) is pointed at it with `SANDBOX_BACKEND_DEFAULT=keboola` +
  `SANDBOX_KEBOOLA_*` and drives sandboxes that are containers of the kai sandbox
  image on the Agnes host: per-container TLS + tokens, `docker pause` at the
  engine's deadline, `connect` resumes, state that survives sidecar restarts.
  The `customer-instance` module gains a per-VM `kai_sandbox_backend`
  (`"e2b"` default | `"docker"`), a tri-state `kai_sandbox_gateway_enabled`
  (keep the gateway while rolling the default back, so no chat is stranded), a
  per-VM `kai_agent_image` override and a module-level `kai_sandbox_image`; the
  startup script mints the shared gateway key, enables the sidecar and cuts the
  sandbox bridge off from the cloud metadata server (`scripts/ops/
  agnes-metadata-harden.sh`, re-applied by `agnes-auto-upgrade` every tick). See
  docs/cloud-chat.md → "Sandbox backend: E2B or local Docker".
