### Added

- Markdown documents, Confluence and Drive pages and converted Office files are split into passages at their headings, and each passage carries the heading hierarchy in `section_path` (for example `Orchestration Trigger V2 > Key requirements`). A passage never crosses a section boundary; a document without headings keeps an empty path. Confluence and Drive documents are indexed again by their next sync; uploaded files get their paths when they are reingested.
