### Fixed
- **Entity resolution no longer merges two records that hold different values of an identifying
  attribute.** With an identifying attribute such as a product's SKU, products named like
  `SKU STRS-5562332` all shared the name key `sku`, and `Rain Shell RS-100` and `Rain Shell RS-200`
  shared `rain shell`, so automatic reconciliation could fold different products into one node.
  Reconciliation and the resolution review plan now keep records whose identifier values differ apart,
  and hold a record without one apart when it matches several such records, proposing it for review
  instead (`identifier_conflict` or `several_candidates`). The identifier-suffix name key is also no
  longer made when what is left names only the attribute or the type.
