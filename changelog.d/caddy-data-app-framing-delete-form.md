### Fixed

- **The in-chat data-app preview still rendered "&lt;host&gt; refused to connect"
  after the previous fix.** That fix expressed the exemption as a
  matcher-scoped set — `@not_data_app not path_regexp ^/apps/[^/]+/` followed by
  `header @not_data_app X-Frame-Options "DENY"`. In this config Caddy folds that
  into the site's unconditional `header` block and the matcher disappears, so
  the edge kept sending the header on every path. `caddy validate` passes, the
  file reads correctly, and the adapted JSON carries a single unmatched handler
  — which is what makes the spelling a trap; it survives in a minimal Caddyfile
  and only collapses in a real one.

  The exemption is now a removal: the site sets `X-Frame-Options "DENY"` as
  before and `header @data_app -X-Frame-Options` strips it for
  `^/apps/[^/]+/`, which keeps its matcher through adaptation. Verified against
  the real file with Caddy's own adapter — an unconditional set on the primary
  host, a path-matched delete beside it, and the legacy alias host untouched.

### Internal

- `tests/test_caddyfile_data_app_framing.py` now asserts what Caddy BUILDS, not
  what the file says: an opt-in Docker test (`AGNES_CADDY_VALIDATE=1`, the same
  gate `test_caddyfile_apps_subdomain_docker.py` uses) adapts the Caddyfile and
  checks the header handlers and their matchers. The text assertions also reject
  the matcher-scoped-set spelling outright, naming why. The previous test passed
  on a file whose behaviour was the opposite of what it claimed — string
  matching cannot see a directive Caddy silently merges away.
