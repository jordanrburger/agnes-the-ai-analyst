### Internal

- `web/mirrors.json` gains a `staged` list: the pages whose React head is built while `web/spa-routes.json` still serves them from Jinja (`spa: false`). Editing either head of such a page now gets the same `frontend-mirror:` notice a flipped page does, saying the React head is not live yet, and `tests/test_frontend_mirrors.py` fails when a `spa: false` route has no `staged` entry. The flip moves the entry to `mirrors`.
