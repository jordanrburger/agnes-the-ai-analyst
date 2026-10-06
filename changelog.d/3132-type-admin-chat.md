### Internal
- **The chat runners dashboard's API is typed.** `GET /admin/chat` and
  `POST /admin/chat/{chat_id}/tail-ticket` now declare response models, so the
  OpenAPI schema and the generated SPA types describe the session list and the
  tail ticket. The JSON sent over the wire is unchanged.
