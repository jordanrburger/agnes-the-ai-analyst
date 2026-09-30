### Fixed
- **Post-login redirect (`next=`) no longer accepts a backslash spelling of
  a protocol-relative URL** (`/\evil.example`, `\\evil.example`) as a
  same-origin path — a browser's URL parser treats `\` exactly like `/` in
  the relative-slash state for a special scheme, and the guard previously
  only tested a literal `//` prefix.
- **A store entity's `video_url` no longer accepts an authority with no real
  host** (e.g. `https://user:pw@/x`) — it checked `netloc` (truthy for
  userinfo/port alone) instead of the parsed hostname, the same class of gap
  already closed in the data-app external-link validator (#2549).

### Internal
- Consolidated five independent server-side "is this URL safe to link to"
  checks onto one shared module (`src/url_safety.py`) with four named
  policies, so a future writer picks a policy instead of re-deriving the
  control-character scheme probe and the backslash protocol-relative
  detection from scratch. Each call site keeps its own error contract
  (raised `HTTPException`, `(url, reason)` tuple, silent default, typed 400).
