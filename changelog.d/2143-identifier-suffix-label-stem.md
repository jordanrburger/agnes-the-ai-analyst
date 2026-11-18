### Fixed
- **Entity resolution no longer joins different products because their names hold only an identifier
  label.** With an identifying attribute such as a product's SKU, a node named after its label and value,
  like `SKU STRS-5562332`, used to get the name key `sku`, so every product named that way merged into one
  node; projects named `Project PRJ-104` had the same hole. The identifier-suffix key is now kept only when
  what remains after the identifier names something besides the attribute's label, the type's name or a
  word such as `id`, `no` or `code`, so `Tarnside Ridge Rain Shell TRRS-9419527` still joins
  `Tarnside Ridge Rain Shell`.
