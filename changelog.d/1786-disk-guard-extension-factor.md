### Changed
- **The disk guard estimates a table read through the DuckDB extension at 3 times its size, not 5.**
  With `features.disk_guard` on, the extension path no longer reserves as much scratch space for
  each table as the gunzip path does, so large tables are held back less often. The path that
  downloads and unzips a file keeps its factor of 5.
