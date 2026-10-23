### Fixed
- Creating a memory domain, approving a memory-domain suggestion or creating a recipe whose slug belongs to a deleted entry now answers 409 `slug_exists` on Postgres instead of 500, the same as on DuckDB.
