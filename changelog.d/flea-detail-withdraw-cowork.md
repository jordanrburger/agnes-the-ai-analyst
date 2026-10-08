### Fixed

- The owner of a pending marketplace upload can withdraw it from the plugin, skill or agent detail page again: the page header menu offered Delete only for an approved or private item, although the API already allowed withdrawing a pending one.
- `GET /api/marketplace/flea/{id}/detail` and the curated plugin detail now return `prefixed_name`, the name the Cowork download serves the plugin under, so the detail page links to it without rebuilding the name in the browser.
