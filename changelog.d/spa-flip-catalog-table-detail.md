### Changed
- The table page at `/catalog/t/{table_id}` now runs on the React app. It shows the same columns, preview, notes, example questions and related tables as before. A table that isn't shared with you still answers 403, and a page opened from a chat citation still leads back to that conversation.

### Removed
- The previous server-rendered table page at `/_legacy/catalog/t/{table_id}` is gone.
