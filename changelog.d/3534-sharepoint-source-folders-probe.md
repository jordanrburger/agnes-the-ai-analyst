### Fixed
- **A large SharePoint collection shows the source folders a reader can open again.**
  The check behind it was cut off after 5 s, but a collection of about 370 000 files needs
  around 10 s for a reader with many access groups, so the folders stayed hidden and the
  check was retried every 10 s. The limit is now 30 s, readers with the same access share
  one check at a time, a result is kept for 5 minutes (a failure for 1 minute) and the
  query reads each folder once instead of each file. A change of access still clears it at once.
