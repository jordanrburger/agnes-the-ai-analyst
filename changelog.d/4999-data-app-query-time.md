### Changed

- **The Query cost section of a hosted data app shows consumption for every source.** It now lists how long the app's queries ran in total, per day and per person, next to the queries and the data scanned, and the chart splits by query time. Data billed appears only for BigQuery, the one source that reports it. The estimated spend and its "Price per TiB for app query spend" setting are gone: the section shows consumption, not dollars. `agnes app query-cost` and the `data_app_query_cost` MCP tool report the same query time and no longer return `spend_usd` or `usd_per_tib`.
