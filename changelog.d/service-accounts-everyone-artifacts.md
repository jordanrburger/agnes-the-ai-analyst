### Fixed
- **A service account no longer reads artifacts shared with everyone.** Opening,
  listing and searching artifacts now follow the same rule as data packages and
  collections: "everyone" reaches people, not service accounts or the identities
  Agnes seeds for itself. An integration that read a company-wide artifact as a
  service account needs that artifact shared with the account's own group or
  with the account directly.
