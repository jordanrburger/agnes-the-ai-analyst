### Fixed

- **The in-chat data-app preview rendered "&lt;host&gt; refused to connect" on every
  deployment behind the bundled Caddy.** `app/middleware/security_headers.py`
  skips its framing headers for proxied app content (`^/apps/[^/]+/`) on
  purpose — a hosted app is user-authored content that legitimately relies on
  being embedded, and the preview pane frames exactly that path. The root
  `Caddyfile` then set `X-Frame-Options "DENY"` for the whole primary site,
  and Caddy's `header` *sets* the value, so the edge silently re-added what the
  app had deliberately left off. Two layers, opposite decisions, the stricter
  one winning without a word. The header is now attached to a matcher carrying
  the middleware's own path pattern, so the two cannot drift apart.

  Scoped and safe: only proxied app content is exempt — `/apps` and
  `/apps/<slug>` (the Agnes-owned list and detail pages) and every other path
  keep `DENY`, as does the legacy alias host, which serves no app content.
  Framing an app cross-site carries no credentials, because every cookie here
  is `SameSite=Lax` or stricter and a Lax cookie is not sent on a cross-site
  frame load; a hostile framer gets an unauthenticated request that the
  proxy's RBAC answers with a login redirect. The preview works because it
  frames same-site. Widening any cookie to `SameSite=None` would make this
  header load-bearing again — `tests/test_caddyfile_data_app_framing.py`
  records that coupling.
