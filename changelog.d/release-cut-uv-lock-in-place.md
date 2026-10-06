### Internal
- The daily release cut rewrites `uv.lock`'s own version line in place instead
  of running `uv lock`. A newer uv on the runner had rewritten the lock's
  `revision` header, so `release-cut-approve.yml` refused the 1.5.0 cut and no
  release was cut while it stayed open.
