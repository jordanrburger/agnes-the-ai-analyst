### Added

- Product events can now leave an instance through the ops export. While `ops_export.include_product_events` (a new setting, off by default) and `product_events` are on and `product_events.endpoint` is empty, each export run uploads the queued events to a Storage table named `agnes_event` (primary key `instance` + `event_id`) and marks them sent only after the upload succeeded, so a failed run loses nothing and a replay adds nothing. `product_events.include_person` still removes the hashed person id, the e-mail domain and the other person fields. With an endpoint set, delivery is unchanged. A missing destination table leaves the events queued.
- `agnes admin ops-export setup --product-events` and the provisioning call's `product_events` field turn product events on for the instance and set `ops_export.include_product_events`, each only when it was never set, so an explicit off is never overwritten.

### Changed

- The product-events status no longer reports `stalled: endpoint_not_configured` while the ops export is provisioned and carries the events; it reports `stalled: ops_export_not_delivering` when the oldest queued event is more than two export intervals old and the table has not succeeded since.
