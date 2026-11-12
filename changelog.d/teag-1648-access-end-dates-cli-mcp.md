### Added
- **Set artifact access end dates from the CLI and MCP.** `agnes artifact share --ends`
  (a date, meaning through that day, or a full ISO time; `--tz` picks the zone) and
  `--no-end` set or remove the end for the people or groups named in the command, with
  `--group everyone` for the Everyone audience. `agnes artifact visibility <id> public --ends`
  and `agnes artifact settings --everyone-ends` do the same for the public link and the
  Everyone audience. `share`, `show` and `settings` print the dates and `--json` carries
  them. The MCP tools `artifact_share` (`ends_at`) and `artifact_settings`
  (`everyone_ends_at`, `public_link_ends_at`) take an ISO time with an offset, and
  `artifact_share_get` returns the dates.
