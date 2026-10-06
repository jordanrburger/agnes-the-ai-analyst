### Fixed

- Graph ingest now raises an `attribute_conflict` review item when two claims on the same edge disagree on an attribute at the same `document_date`, as it already did for nodes. The edge item carries `edge_id`, `src`, `edge_type` and `dst` alongside `key`, `document_date` and `values`.
- Graph ingest raises `attribute_conflict` review items, for nodes and edges alike, only for disagreements at the attribute's latest dated claim, the same rule the read projection applies. An older same-date disagreement that a later claim has since superseded is no longer reported when that later claim is ingested.
