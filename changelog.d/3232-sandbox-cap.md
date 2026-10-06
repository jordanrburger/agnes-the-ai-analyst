### Fixed

- **Parked chat sandboxes can no longer fill a VM's memory on the local
  sandbox gateway.** With `chat.provider: kai-agent` on the docker sandbox
  backend, a paused sandbox kept its memory (up to `KAI_SANDBOX_MEM_LIMIT`,
  1 GB) for 14 days and nothing limited how many there were, so scheduled
  agents and test chats grew one instance to over a hundred and thrashed the
  host. The gateway now keeps at most `chat.kai_max_total_sandboxes` sandboxes
  (default 20, running and paused together; 0 disables). Creating one past the
  limit removes the least-recently-paused sandbox first; a running sandbox is
  never removed, so when every one is running the new chat is refused with a
  503 naming the limit. Lowering the limit trims the surplus within seconds.
  The key is set in `/admin/server-config`, read by the apps-runner sidecar
  from the shared overlay on every pass, so it applies without a restart. A
  removed sandbox's files in `/home/kai` are gone with it (the transcript and
  the harvested `outputs/` copies are not); the next turn builds a fresh
  sandbox from the workspace template.

### Added

- **`agnes doctor` and `GET /api/admin/doctor/support` report the local chat
  sandbox count.** A new `kai_sandboxes` section carries running and paused
  sandboxes against the limit and turns to a warning once the host is at it;
  the gateway's `/e2b/readyz` now includes the same `sandboxes` counts.
