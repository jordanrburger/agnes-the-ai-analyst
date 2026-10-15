### Added
- **Admins set the default time and time zone of the personal agent's daily
  digest.** Two new settings in `/admin/server-config`, section
  `personal_agent`: `default_digest_time` (`08:00`) and `default_timezone`
  (`UTC`). Everyone who has not chosen their own time or zone follows them,
  and a change applies at the next digest sweep without a restart. On
  upgrade, a digest time of `08:00` (the old built-in default) becomes
  "follow the instance default"; only other times stay pinned as personal.
- **Change your digest time by telling your artifact agent.** In a chat with
  your personal artifact agent, "send me the digest at 11" or "use Prague
  time" changes the setting after you approve the change; it can also pause or
  resume itself and switch automatic following. Existing personal agents get
  these standing instructions on the next agent sweep unless they already
  have instructions of their own.

### Changed
- **Your digest time and time zone can go back to the instance default.** The
  settings answer (`GET /api/me/personal-agent/settings`) now carries the
  effective time and zone with a `personal` or `instance_default` source for
  each; `PATCH` with `null`, `--digest-time default` / `--timezone default`
  in `agnes artifact follow settings`, `"default"` in the
  `personal_agent_settings` MCP tool, or clearing the field on the Your
  artifact agent page resets it. The page now saves only the fields you
  changed, so saving no longer pins the defaults as your own.
