### Fixed
- Newly generated Python data apps using the DuckDB cache template preserve the original refresh error in their status instead of hiding failed data pulls or commits behind a rollback error. Existing generated apps are unchanged.
