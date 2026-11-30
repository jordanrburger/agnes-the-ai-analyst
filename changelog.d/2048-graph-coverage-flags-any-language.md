### Fixed
- **Graph coverage flags and the second pass work on documents in any language.** Amounts,
  persons, ids and sentence ends were found with English rules: "12,5 %" was flagged as
  "5 %", "1 234,50 Kč", "2,5 mil. Kč" and "1.234,50 €" were missed, and "Novák J." or a
  Cyrillic id was not seen. Amounts now read space, dot, comma and apostrophe grouping and a
  comma decimal, more currency codes, signs and names, and scale words such as "mil.",
  "Mio." and "млн". Persons, ids and sentence starts work in any script with upper and lower case letters (Latin, Cyrillic, Greek); scripts without case, such as Chinese, are not covered yet. The second pass also
  routes an amount by the attribute's declared type (currency, percent), not only by its
  English name. Amounts with a unit word ("kg", "hours", "employees") are still found
  by their English names only.
