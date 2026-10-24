### Fixed
- **`agnes admin telemetry` and `agnes admin conversations export` tell a signed-in
  non-admin that admin access is required** instead of sending them to `agnes auth login`;
  only a 401 still points to signing in.
