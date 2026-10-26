### Added
- **An artifact webhook or a URL watch channel can send one extra request header with every delivery.** For a
  receiver that wants its own credential (an API key behind a gateway): add `Authorization` or an `X-…` header
  with `agnes artifact webhook add`, `webhook test-url`, `channel add` or `channel update` (`--header "Name: value"`,
  or `--header-stdin` to keep the value out of shell history; `--clear-header` removes it), through the API
  (`auth_header: {name, value}`) or an agent. The value is stored encrypted, bound to its webhook or channel and URL,
  and never shown again: lists show only the header's name. `x-agnes-signature` is unchanged, and Agnes' own and proxy
  headers cannot be set. Needs the server's vault key (`409 vault_key_not_configured` otherwise). See
  [Artifacts: webhooks](docs/artifacts.md#webhooks).
