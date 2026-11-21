### Added

- Fact extraction can keep a fact whose id spells its type with a hyphen, space or other case, such as `product-category:rain-shell` for a `product_category` node, instead of dropping it with its relationships as off-ontology. The run report counts these as `facts_ids_canonicalised`. Behind the `extraction_facts_canonical_id_prefix` switch, off by default.
