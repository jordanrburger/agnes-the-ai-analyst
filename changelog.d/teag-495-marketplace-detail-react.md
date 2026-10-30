### Internal
- **Marketplace detail pages have a React head, staged behind the Jinja ones.**
  The six plugin, skill and agent detail routes under `/marketplace/flea/…` and
  `/marketplace/curated/…` render in React once flipped; until then users keep
  the Jinja pages. A new `GET /api/marketplace/flea/{entity_id}/viewer` returns
  what the reader may do with a flea item (archive, hard delete, restore a
  version, verification) and its review state, which the Jinja pages read from
  the server context.
