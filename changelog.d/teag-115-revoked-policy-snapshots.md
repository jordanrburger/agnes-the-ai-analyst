### Fixed
- **A policy-filtered snapshot no longer becomes readable again after its table
  grant is revoked.** `agnes pull` withheld the snapshot view while the table
  was still listed, but once the revoked table dropped out of the manifest the
  next pull registered the old view again. A snapshot that recorded its
  policied table now stays withheld while the manifest lists that table
  nowhere, and returns when the grant does (TEAG-115).
