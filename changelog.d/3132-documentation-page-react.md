### Changed
- A user guide page (`/documentation/<page>`) now renders in the new web app. Its headings are permalinks, "All documentation" above the title leads back to the guide's index, and the page list beside the article marks the page you are on. Content, links and the 404 for a page whose feature is off are unchanged.

### Removed
- The server-rendered version of a user guide page and its Markdown-to-HTML renderer; `GET /api/documentation/{slug}` is what the page reads.
