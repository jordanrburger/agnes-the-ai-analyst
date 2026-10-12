### Fixed
- **BREAKING** **SharePoint: switching a scope to mirrored access mode is refused, and the
  subtree sweep no longer runs, because both removed the scope's documents.**
  `POST …/scopes`, `POST …/scopes/bulk` and `PATCH …/scopes/bulk` (`agnes
  admin sharepoint scope set-mode`) answer `409 mirrored_mode_retired` when
  they would make a scope mirrored that is not mirrored already; a scope
  already mirrored keeps working and can be switched to `manual`. The daily
  `sharepoint-subtree-sweep` schedule is gone, `POST …/subtree-sweep` answers
  `409 subtree_sweep_retired`, the **Re-check folder permissions** button is
  removed, and a sweep job queued before the upgrade finishes without touching
  any scope. Exclusions the sweep already recorded stay as they are. The ACL
  sync also treats a Graph permission with an empty `inheritedFrom` as
  inherited (#4176).
