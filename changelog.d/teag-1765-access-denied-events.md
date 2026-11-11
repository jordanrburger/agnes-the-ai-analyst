### Added
- **Product events can record why a person was refused a table.** With the
  `product_events_access_denials` switch on (off by default, needs
  `product_events`), each refusal on a query, catalog read, snapshot or data
  download records `data.access_denied` with the reason, the next step and the
  table id when the table is registered. The refusal answer itself does not
  change. See `app/user_docs/usage-reporting.md`.
