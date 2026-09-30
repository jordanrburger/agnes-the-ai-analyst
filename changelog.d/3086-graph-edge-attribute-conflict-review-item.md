### Fixed

- Graph ingest now raises an `attribute_conflict` review item when two claims on the same edge disagree on an attribute at the same `document_date`, as it already did for nodes. The edge item carries `edge_id`, `src`, `edge_type` and `dst` alongside `key`, `document_date` and `values`.
