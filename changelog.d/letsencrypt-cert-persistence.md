### Fixed
- **A Terraform-deployed VM keeps its Let's Encrypt certificate across a VM
  replacement.** Caddy's storage (`/data` in the container — issued
  certificates and the ACME account key) moves from the `caddy_data` named
  volume on the boot disk to `/data/caddy` on the persistent data disk, which
  a replacement does not touch. Previously every replacement ordered a fresh
  certificate, and Let's Encrypt allows five per exact set of identifiers per
  seven days — counted across accounts, refilling one slot every 34 hours. The
  module pre-creates the directory `0700 root:root` and keeps it out of the
  startup script's boot-time `chown -R 999:999`, so the private keys stay
  unreadable to the application container. Deployments that pin the module and
  the image separately must take the module first, with a VM replacement, and
  the image second — see `docs/DEPLOYMENT.md`. Unchanged for local development
  and the flat layout, which keep the named volume.
