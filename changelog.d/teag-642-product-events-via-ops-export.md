### Added

- Product events can now leave an instance through the ops export. While `product_events` is on and `product_events.endpoint` is empty, each export run uploads the queued events to a Storage table named `agnes_event` (primary key `instance` + `event_id`) and marks them sent only after the upload succeeded, so a failed run loses nothing and a replay adds nothing. `product_events.include_person` still removes the hashed person id, the e-mail domain and the other person fields. With an endpoint set, delivery is unchanged. A missing destination table leaves the events queued.
- `agnes admin ops-export setup --product-events` and the provisioning call's `product_events` field also turn product events on for the instance, unless `product_events.enabled` was already set, so an explicit off is never overwritten.

### Changed

- The product-events status no longer reports `stalled: endpoint_not_configured` while the ops export is provisioned and carries the events.
