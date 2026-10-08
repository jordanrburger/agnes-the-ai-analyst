### Fixed

- The owner of a pending marketplace upload can withdraw it from the plugin, skill or agent detail page again. The page header menu offered Delete only for an approved or private item, although the API already allowed withdrawing a pending one.
- The plugin detail page offers **Download for Cowork** only once the plugin is actually served to you (installed, or in your stack). Before, it also showed the link for a plugin you had not added yet, and that download returned 404. `GET /api/marketplace/flea/{id}/detail` and the curated plugin detail now return `prefixed_name`, the name the Cowork download serves the plugin under, or `null` when it is not served to the caller.
