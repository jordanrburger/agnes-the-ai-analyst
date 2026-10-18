### Internal
- `rollback.yml` also writes the failed build's `deprecated-*` marker into the
  Artifact Registry mirror when it is configured, copied by digest and
  verified, so a consumer that checks the mirror for a rolled-back build sees
  the same marker as one that checks GHCR.
