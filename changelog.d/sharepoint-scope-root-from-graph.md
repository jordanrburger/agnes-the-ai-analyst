### Fixed
- **SharePoint: a folder scope's drive-relative root now comes from Graph, not from its
  display path.** Scopes created by bulk-add or by a site split store a drive-relative
  path or a bare folder name where the wizard stores `Site / Library / Folder`, and the
  root derived from that label was wrong for them. Two effects follow. Speed: a
  remainder shard built its exclusions from the wrong root, so it never matched its
  packed sibling folders and re-downloaded and re-converted the whole scope once per
  shard; remainders now skip those items. Access control: for mirrored scopes created
  that way, the folder exclusions and permission-zone routes recorded by the ACL sweep
  carried the same wrong prefix and never matched, so content under an unreadable or
  inheritance-breaking folder could be ingested into the wider-audience collection.
  The crawl now resolves every permission zone and every folder exclusion from Graph
  by its item id on each run and ignores the path stored with it, so a folder moved
  or renamed inside its scope is still excluded or routed at its new location. A file
  exclusion is matched by the file's item id alone, never by its stored path, so a
  moved or renamed file stays excluded and a different file that later lands at the
  old path is not. The next ACL sweep rewrites the stored paths and removes documents
  that had leaked. A zone or folder exclusion with no item id, a scope whose root
  cannot be resolved from Graph, or an item Graph returns without a parent path fails
  that scope only and leaves its previous exclusions untouched in the ACL sweep.
- **SharePoint: persisted shard plans are versioned.** A plan written before this fix
  (or before the 2026-09 remainder-scope fix) is re-planned on the next run instead of
  being reused, and a shard job queued before the upgrade ends without crawling and
  marks its run stopped; the next run re-plans by itself. The shard-plan preview lists
  scopes it could not resolve under `scope_errors`, and
  `agnes admin sharepoint shard-plan` and the admin preview now print them. A shard whose
  scope root lookup fails now shuts its worker pool down and ends as a failed shard. A
  shard whose scope folder was moved or renamed since the plan was built ends without
  crawling and marks the saved plan invalid, so the next run re-plans instead of
  reprocessing the folder's siblings.
