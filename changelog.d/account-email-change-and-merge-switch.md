### Added
- **Account email change and merge, behind a rollout switch.** The
  `account_email_change_and_merge` switch (off by default) gates admin email
  change, merging a duplicate account into the original, and SSO follow of a
  changed email. This step adds the switch and the merge record table; nothing
  is visible until the switch is turned on.
