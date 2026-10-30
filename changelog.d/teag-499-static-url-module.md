### Internal
- `static_url`, the cache-busted `/static/` URL builder, moved from
  `app/web/router.py` to `app/web/static_assets.py`; the SPA shell, rail
  model, home and MCP-connect APIs and the favicon resolver import it from
  there instead of the Jinja router.
