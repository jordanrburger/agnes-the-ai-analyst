### Fixed
- **Auto-upgrade no longer reports image drift on every tick on a role split
  with a single `api` service.** Such a deployment defines no `app` service,
  so the tick found no running container to compare against the tag and ran
  `docker compose up -d` every five minutes. When the compose config has no
  `app` service but has `worker`, the tick now compares the image `worker`
  runs, as the multi-replica role split already does.
