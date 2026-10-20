### Changed
- **`agnes global enable` and `agnes global status` now name the workspace folder the global layer
  reads from.** With a workspace already set up, `agnes global enable` says that the folder stays
  as it is, that other folders read its local data and that only sessions run in it are uploaded.
  `agnes global status` has a `workspace` row with its path, and marks it `drifted` once the folder
  has been moved or deleted, together with the fix: run `agnes init` in its current folder. Before,
  a moved workspace left the data tools in other folders finding nothing, with no warning.
