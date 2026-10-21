### Fixed
- **A SharePoint access walk of a drive with more than 65,535 files no longer
  fails at commit.** The commit sent one query parameter per file it saw and
  hit the Postgres limit of 65,535 parameters, so the walk failed after it had
  read the whole drive, and every retry failed the same way. Files the walk did
  not see are now found by their binding version, and lists of ACL roots and
  folders go to Postgres as one array parameter.
