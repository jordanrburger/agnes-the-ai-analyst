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
  The crawl now re-resolves any stored folder exclusion or zone path that is not under
  the scope's real root, and the next ACL sweep rewrites them and removes documents
  that had leaked. A scope whose root cannot be resolved from Graph fails for that
  scope only, and leaves its previous exclusions untouched in the ACL sweep.
- **SharePoint: persisted shard plans are versioned.** A plan written before this fix
  (or before the 2026-09 remainder-scope fix) is re-planned on the next run instead of
  being reused, and a shard job queued before the upgrade ends without crawling and
  marks its run stopped; the next run re-plans by itself. The shard-plan preview lists
  scopes it could not resolve under `scope_errors`, and
  `agnes admin sharepoint shard-plan` and the admin preview now print them. A shard whose
  scope root lookup fails now shuts its worker pool down and ends as a failed shard, and a
  permission zone whose stored path is outside the scope's root with no item id to
  re-resolve it now skips that scope instead of silently not routing.
