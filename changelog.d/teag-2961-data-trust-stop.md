### Added

- **An app page says when its numbers can't be trusted yet.** An app can declare a data
  check (`trust` in `agnes-config/views.json`): the read-only action that answers ok,
  stale or blocked for a month, and the pages it covers. When a month's data is old, those
  pages get an Old data bar naming the tables and when they were imported, with See data
  sources. When a company's data hasn't arrived or a data check failed, the page is covered
  by a Not ready stop with up to three plain reasons, See what failed and Show the numbers
  anyway; after that a Not ready bar stays above the numbers. The bar can't be closed and is
  checked again every 5 minutes. New `GET /api/data-apps/{slug}/trust`, audited as
  `data_app.trust_read`. See [Data apps](/documentation/data-apps).
