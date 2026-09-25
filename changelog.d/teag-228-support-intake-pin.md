### Changed
- **`support.intake_url` is a lockable credential endpoint.** The support
  intake secret is sent there, so a deployment can pin it with
  `AGNES_CONFIG_ENDPOINT_LOCKS` like the Keboola and Databricks endpoints: the
  pin wins over the admin overlay and over `AGNES_SUPPORT_INTAKE_URL`, the
  `/admin/server-config` panel shows it read-only and refuses a save to it,
  and the diagnostics count a pinned URL as a touched setting.

### Fixed
- Saving any field of the `support` section in `/admin/server-config` no
  longer overwrites a value that lives only in the static `instance.yaml`:
  the panel now renders each leaf's in-force value as its default instead of
  a blank URL and cutover and a 900-second retry interval.
