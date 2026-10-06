### Internal
- Built a React route for `/admin/store` (store moderation: pending agent
  shares, verification requests, submission-queue and marketplace summary
  cards), composed from existing patterns and reachable at `/_legacy/admin/store`.
  Registered `spa: false` in `web/spa-routes.json` — the Jinja page keeps
  serving production until an owner reviews and flips it.
