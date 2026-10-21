### Added

- Certified queries have a **Refresh when a reader opens a report** switch (owner or admin) on the certified query page, `agnes certified-query refresh-policy` and `PUT /api/certified-queries/{query_id}/refresh-policy`. With it on, report entries that use the query are refreshed when a reader opens the report, while the certification is current and its daily check is healthy, so their verification no longer lapses as "data too old".
