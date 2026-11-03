### Fixed
- **The where-filter builder on Admin → Tables no longer rewrites or drops filters.** A stored
  filter the rows cannot show exactly (an operator such as `in`, an extra key, a number value, a
  value with surrounding spaces) now opens in raw JSON and is saved as written, instead of being
  turned into `eq` or stripped when another row is edited. A row without a column or a value is no
  longer left out on save: the row says what is missing, and saving is refused with
  "Every filter needs a column and at least one value."
