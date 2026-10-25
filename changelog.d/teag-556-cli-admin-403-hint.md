### Fixed
- **`agnes admin telemetry`, `agnes admin conversations export` and `agnes setup first-sync`
  no longer send a signed-in non-admin to `agnes auth login`** when the server refuses for
  a missing admin right; the telemetry and conversations commands show the server's refusal,
  and only a 401 still points to signing in.
