### Changed
- **The Artifacts reader host now gets its certificate the way the main host does.** The bundled `Caddyfile` reader-host block follows `CADDY_TLS`: Let's Encrypt or an internal certificate when the instance selects it, the on-disk certificate otherwise, so a corporate-PKI deployment no longer needs a hand edit that an upgrade overwrites. `scripts/ops/agnes-tls-rotate.sh` adds `AGNES_ARTIFACTS_HOST` and `DOMAIN_ALIAS`, when set, as extra subject alternative names in the CSR it generates; a certificate issued without the reader host must be re-issued before enabling Artifacts.

### Added
- **The multi-tier proxy serves the Artifacts reader host.** `deploy/caddy/Caddyfile.mtier` has a reader-host block (set `AGNES_ARTIFACTS_HOST`) with the same header posture as the single-node proxy, proxied to the api replicas.
