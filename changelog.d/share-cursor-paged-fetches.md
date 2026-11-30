### Changed
- **Live reports that read the same paged CRM table from several queries open
  faster.** Within one refresh the table is read once and every query that
  declares the same paged input reuses those pages, still with its own access
  checks, budget and audit record per page.
