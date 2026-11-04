### Added
- **Switch `graph.source_anchors` (`graph_source_anchors`, off by default) lets a graph Claim cite a Source Record instead of a Document.**
  Artifacts and tables are the first two kinds. On every read, the source's own access rule decides whether
  the caller may use the Claim, so an unshare or a trash takes effect at once, for admins as well: an admin
  in super admin mode does not read Claims from someone else's private artifact. Nothing writes these Claims
  yet. Off, or while `sharepoint.read_model` is `document`, none can be written, and any already written are
  hidden from everyone. `scripts/leak_matrix.py` gains a `fact_subjects[].source` check, to run before and
  after an unshare.

### Changed
- **Hidden source collections stay out of every collection listing, lookup and grant.** The grant picker,
  document-name matching and all `/api/collections/{id}` routes refuse them, for admins too.
