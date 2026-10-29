### Fixed
- **Faster catalog listings with many collection tables.** The API, CLI and MCP catalog reuse parquet discovery within each request instead of repeatedly walking the extract tree for every missing table file.
