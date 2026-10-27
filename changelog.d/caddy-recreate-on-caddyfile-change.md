### Fixed
- **A changed Caddyfile now takes effect on running instances.** The automatic
  upgrade replaced the Caddyfile on disk but left the running proxy reading the
  copy it started with, so proxy fixes shipped in a release stayed inert until
  the proxy container happened to be recreated. The upgrade now recreates the
  proxy when the file it serves differs from the current one; expect a few
  seconds of refused connections on that tick.
