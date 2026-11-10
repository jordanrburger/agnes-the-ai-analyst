### Added
- **Agnes suggests the parent folder when most of its subfolders are SharePoint scopes.**
  A scope on the parent covers every subfolder, including ones created later;
  one scope per subfolder never reaches a new folder. When three or more, and
  at least half, of one folder's subfolders are scopes, the connect flow's
  Scope step offers to use the parent instead, and `agnes admin sharepoint
  scope bulk-add` prints the same suggestion (`parent_scope_proposals` in the
  API). Nothing is confirmed automatically. Behind the rollout switch
  **Suggest the parent folder as a SharePoint scope**
  (`features.sharepoint_parent_scope_proposal`), off by default.
