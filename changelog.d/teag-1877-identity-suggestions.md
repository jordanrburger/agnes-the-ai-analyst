### Changed
- **The resolution plan suggests the Identifying Attributes that close duplicates.** `scripts/facts_resolution_plan.py`
  now proposes each attribute with its role (identifier, alias or person name) and how many Nodes it would join on
  top of the rules already on, and leaves out attributes that join nothing. It finds SKUs even when some products are
  named only by their SKU, proposes a former name as an alias rather than an identifier, and proposes a person type's
  `name` as a person name. See
  [Admin guide](/documentation/admin-guide#keep-one-entity-on-one-node-as-documents-are-extracted).
