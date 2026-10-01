### Changed
- **A corporate-PKI deployment gets the Artifacts reader host from its own certificate.** `scripts/ops/agnes-tls-rotate.sh` now adds `AGNES_ARTIFACTS_HOST` and `DOMAIN_ALIAS`, when set, as extra subject alternative names in the CSR it generates, and Caddy serves the reader host from that already-loaded certificate instead of attempting public ACME. When the existing certificate does not cover those names, the rotator regenerates `cert.csr` from the existing key (the key is never replaced) and logs that it is ready to submit to the CA; the self-signed bring-up certificate carries the same names.

### Added
- **The multi-tier proxy serves the Artifacts reader host.** `deploy/caddy/Caddyfile.mtier` has a reader-host block (set `AGNES_ARTIFACTS_HOST`) with the same header posture as the single-node proxy, proxied to the api replicas.
