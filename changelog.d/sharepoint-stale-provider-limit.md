### Fixed
- The SharePoint source card, the `/admin/extraction` banner and `agnes admin sharepoint runs` no longer report "paused: provider limit" for a refusal whose cooldown has expired: they now list only a condition that still holds work back. A scan-OCR refusal is also cleared once a later crawl's OCR calls succeed, instead of waiting for a facts pass that may never run.
