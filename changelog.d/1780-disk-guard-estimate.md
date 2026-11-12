### Changed
- **The disk guard estimates the disk a table sync needs.** With `features.disk_guard` on, a Keboola
  table sync or a materialized sync no longer starts only because the free space is above the disk
  floor: each table's expected need (the size Keboola reports for it, else the size of its last sync,
  times a factor for the way it is fetched) must fit in the free space above the floor together
  with the tables of the same run let through before it. A table that does not fit waits for disk
  and its reason names the estimate. A table whose size is unknown is checked against the floor only.
