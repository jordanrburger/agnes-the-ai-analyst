### Added
- **A table access rule can stop granting rows at a fixed time.** With the `synced_row_rules` switch on, a rule may
  compare `CURRENT_TIMESTAMP` with a zoned instant, such as
  `CURRENT_TIMESTAMP < TIMESTAMPTZ '2026-11-12 18:00:00+00:00'`; any other use of `CURRENT_TIMESTAMP` is refused with
  `policy_time_comparison`. The Power BI sync uses it so a stopped sync shows 0 rows after 48 hours.

### Fixed
- **Cached rows no longer outlive a rule's time limit.** The data-app query cache and the table preview cache skip
  tables whose rule has a time limit ahead, and artifact live-data results computed before a passed limit are withheld
  until refreshed. Snapshots already downloaded with `agnes pull` are not covered.
- **The table preview cache keys a filtered sample by the rule and identity that produced it.** A change of group
  membership during a preview could store the old rows under the new membership's key.
