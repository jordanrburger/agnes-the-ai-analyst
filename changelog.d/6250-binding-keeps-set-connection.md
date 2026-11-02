### Fixed
- **A SharePoint file no longer keeps broader access after it moves on a drive
  that two connections cover.** When one connection's content sync re-bound an
  edited file that the other connection had bound to its permission set, the
  file's binding switched connection but kept the old set. Neither connection
  then applied later permission changes to it (a move into a narrower folder,
  narrower permissions on its folder) until the next full walk. The binding
  now stays with the connection that owns its set (#6250).
