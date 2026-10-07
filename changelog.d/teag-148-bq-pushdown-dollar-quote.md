### Fixed
- A remote BigQuery query containing or ending with the internal quoting tag is now pushed down intact, without re-escaping its SQL.
