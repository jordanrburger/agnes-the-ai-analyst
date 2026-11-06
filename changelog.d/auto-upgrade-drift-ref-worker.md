### Fixed
- **Auto-upgrade no longer reports image drift on every tick on a role split
  with a single `api` service.** Such a deployment defines no `app` service,
  so the tick found no running container to compare against the tag and ran
  `docker compose up -d` every five minutes. On such a deployment (no `app`
  service, a `worker`, and one `api` service rather than `apiN` replicas) the
  tick now compares the image its `api`, `gateway` and `worker` services run,
  and recreates the stack when any of them is stopped or still on another
  image, so an `api` left behind by a partial upgrade is repaired on the next
  tick. A role split with `apiN` replicas keeps comparing `worker` and
  upgrading the replicas one by one, as before.
