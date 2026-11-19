### Added
- **Graph reads compare dates, number ranges and list items, with `graph_typed_values` on.** The ontology can
  declare an attribute `number`, `integer`, `date` or `datetime`, and such values are now also read as typed
  values when facts are stored. "1,200" and "$1,200" both count as 1200, with `$` kept as the unit, and text
  such as "about a dozen" counts as unparsed. Attributes declared `list: true` keep each item of a JSON array.
  `graph_search` and `graph_aggregate` take `before` and `after` (strict, with datetimes in UTC) and `contains`,
  over REST, the CLI (`--filter start_date:after=2024-11-18`) and MCP. An exact answer never adds values in
  different units: it shows each unit's own count and value instead. The stored value and its quote are
  unchanged. Facts stored before the switch was on need `scripts/graph/rebuild_typed_values.py` once. See
  [Finding data](/documentation/finding-data).
