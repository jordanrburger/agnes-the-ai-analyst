### Fixed
- **The Slack app manifest on `/admin/server-config` is accepted by Slack
  again.** Slack rejected it with "Invalid additional property:
  slash_commands" because the slash commands sat at the top level instead of
  under `features`. The manifest now nests them correctly and lists the
  `commands` scope they need, in both the HTTP and Socket Mode variants.
