### Fixed
- Opening a metric whose data is not shared with you (`GET /api/metrics/{id}`, the metric citation panel in chat, metric approvals) now answers 403 naming only the metric. It used to name the id of the table behind the metric, a table you could not read and had not asked about.
