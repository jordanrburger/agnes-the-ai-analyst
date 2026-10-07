### Changed
- **A parked local chat sandbox releases its memory after an hour and keeps
  its files.** With `chat.provider: kai-agent` on the local sandbox gateway, a
  sandbox paused for `chat.kai_stop_paused_after_s` seconds (default 3600, `0`
  keeps it paused) is now stopped instead of staying frozen in memory. The
  chat's next message starts it again with its `/home/kai` intact, about a
  second slower than a resume. The setting is editable in
  `/admin/server-config` and applies without a restart. Stopped sandboxes
  still count toward `chat.kai_max_total_sandboxes`, and `agnes doctor`
  reports them.

### Fixed
- **A Docker daemon restart or host reboot no longer deletes every parked
  local chat sandbox.** A paused sandbox comes back `exited` after a restart,
  and the gateway used to remove it as dead, losing the chat's files. It is
  now kept and started on the chat's next message.
