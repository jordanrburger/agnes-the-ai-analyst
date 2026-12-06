### Internal
- `scripts/ci/install-from-lock.sh` lets uv keep and reuse its package cache when `INSTALL_UV_CACHE`
  is set; without it the script still passes `--no-cache`, as the image build needs. With the repository
  variable `CI_LOCK_INSTALL_CACHE` set to `true`, the `ci.yml` jobs that install from the lock
  restore a package cache that only the new `lock-install-cache` job writes, on a push to `main` or
  the nightly run. Unset, the jobs download every package as before and no longer restore or save
  the empty `setup-uv` cache.
