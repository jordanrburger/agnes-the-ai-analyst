### Internal
- The server routes that stay once every page is React (redirects, logout and
  view-as POSTs, `/install`, `/artifacts/handoff`, the debug throws and the
  final 404) moved from `app/web/router.py` to `app/web/server_routes.py`, and
  the shell's Jinja environment to `app/web/shell_templates.py`. No behaviour
  change (TEAG-499).
