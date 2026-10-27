### Fixed
- **Pin to Home appears again under a one-number chat answer.** With the
  `home_dashboard` switch on, an answer whose query returned a single number
  offered no Pin to Home button, live or after a reload: a live tool step never
  recorded the pin candidate, and a query result that arrived as JSON text kept
  its MCP envelope, so no number was found in it. The same unwrapping fixes the
  facts evidence line and preview for a `graph_claims` result that arrives as
  text.
