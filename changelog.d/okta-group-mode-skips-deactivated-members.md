### Fixed
- **A person suspended or deactivated in Okta now loses their Okta groups when
  the Okta group source reads memberships per group.** Okta keeps such users in
  a group's member list; Agnes used to mirror them like everyone else, so they
  kept data access through those groups. They are now skipped: a bound account
  ends `user_gone` with no Okta groups, as in per-user mode, and **Test** counts
  only current members.
