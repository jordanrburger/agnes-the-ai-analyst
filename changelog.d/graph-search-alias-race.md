### Fixed
- Knowledge Graph type-only searches select readable Nodes before loading their details, keeping large result sets bounded without shortening a reader's page.
- Concurrent Claim ingestion of the same Node identifier reuses one Node instead of creating duplicate Nodes, including opposite-direction Relationships whose endpoints are not yet known.
