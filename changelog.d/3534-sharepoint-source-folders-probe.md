### Fixed
- **A large SharePoint collection shows the source folders a reader can open again.**
  The check behind it was cut off after 5 s, but a collection of about 370 000 files needs
  around 10 s for a reader with many access groups, so the folders stayed hidden and the
  check was retried every 10 s. The limit is now 30 s, readers with the same access share
  one check at a time, a failed check is kept for 1 minute (was 10 s), and the query reads each
  folder once instead of each file. Readers share a result only when their file rules are
  identical, not only their access groups.
