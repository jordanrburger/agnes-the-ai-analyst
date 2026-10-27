### Changed

- **The Query cost section of a hosted data app shows consumption for every source.** It now lists how long the app's queries ran in total, per day and per person, next to the queries and the data scanned, and the chart splits by query time when no BigQuery spend is billed. Estimated spend appears only for BigQuery, the one source that reports billed data. `agnes app query-cost` and the `data_app_query_cost` MCP tool report the same query time.
