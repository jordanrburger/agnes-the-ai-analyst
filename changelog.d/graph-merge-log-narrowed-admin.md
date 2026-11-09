### Fixed
- **The Knowledge Graph merge tools now need a full-surface admin credential.** `GET /api/admin/graph/merges` names every alias a merge
  moved, whatever collection it came from, so a `surface=stack` PAT could read names of Nodes it couldn't otherwise see, and it could also
  apply, undo and separate on them. All four routes now refuse that token with `403`, so `agnes admin graph merge`, `merges`, `undo` and
  `separate` stop working with the token `agnes login` creates. Run `agnes init --as-admin`, or use a browser session or a
  full-surface personal access token.
- **A merge refuses a row of the Entity List as the Node to merge away (`listed_organisation`).** Each row stays its own Organisation, so
  two rows can't be merged. Merging an organisation from documents into a row still works.
- **`agnes admin graph records remove` says when another sweep held the lock.** It used to report 0 empty graph entries cleared; the
  response now has `orphan_sweep_skipped`, and the CLI says the entries weren't cleared.
