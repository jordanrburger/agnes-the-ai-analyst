### Internal
- The Artifact Registry mirror now carries every image tag the release
  workflows publish to GHCR: `release.yml` adds `sha-*`, `dev-<slug>` and
  `dev-<prefix>-latest`, and `image-rich.yml` pushes its `-rich` tags there
  too through the same Workload Identity Federation login.
