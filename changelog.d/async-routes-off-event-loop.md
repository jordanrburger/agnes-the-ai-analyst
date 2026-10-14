### Internal
- `PATCH /api/me/display-name`, `POST /api/me/elevation` and `POST /api/telegram/verify`, `POST /api/telegram/unlink` and `GET /api/telegram/status` now run in the threadpool, so their repository calls no longer block the event loop and stall other requests in the same process. Responses are unchanged.
