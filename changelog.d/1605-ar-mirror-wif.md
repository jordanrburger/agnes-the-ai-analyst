### Internal
- The release workflows authenticate the optional Artifact Registry mirror
  through GitHub OIDC and Workload Identity Federation instead of a stored
  service-account key, mirror only `main` builds, publish `rapid` there too,
  and `rollback.yml` re-points the mirror's `stable` and `rapid` together with
  GHCR's. The on-prem and quickstart guides note that pulling the GHCR image
  will need `docker login ghcr.io` once the package is private.
