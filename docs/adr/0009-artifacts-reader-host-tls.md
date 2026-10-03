---
status: accepted
---

# The Artifacts reader host follows the instance's TLS mode

The reader host (`artifacts.host`) is a second hostname served by the same
proxy. Its site block used to always request a public ACME certificate. That
fails behind a corporate certificate authority, where the main host is served
from certificates on disk and there is often no public DNS or inbound port 80.

The reader host now gets its certificate the same way the main host does. In
ACME mode nothing changes. In certificate-on-disk mode, the certificate
rotator includes the reader host, and the domain alias when one is set, as
extra subject alternative names in the CSR it generates. Caddy does not
request a certificate for a hostname that an already loaded certificate
covers, so the reader-host block serves from the main certificate with no
`tls` directive of its own. One certificate covers every hostname the
instance serves, and nothing in the host files needs a hand edit that an
upgrade would overwrite. The multi-tier proxy gets the same reader-host
block.

## Considered Options

- **A separate certificate per hostname.** This means more files and more
  rotation work for operators. One SAN certificate matches how corporate CAs
  usually issue.
- **A wildcard certificate.** It is supported as an operator choice, but it
  cannot be the default, because many corporate CAs refuse to issue them.

## Consequences

- An on-prem operator asks the CA for one certificate whose SANs include the
  reader host.
- An instance that already holds a certificate without that SAN must
  re-issue it before enabling Artifacts.
- Verified with `caddy:2-alpine` and a test CA: a certificate on disk whose
  SANs cover the main and reader hosts serves both names, and Caddy schedules
  no automatic certificate for the reader host; the same holds for a
  certificate whose only SAN is a wildcard one label above both hosts (two
  sibling names; with the reader host named `hub.<DOMAIN>` the certificate
  needs `DOMAIN` plus `*.<DOMAIN>`, because a wildcard for the parent of
  `DOMAIN` does not cover the reader host). With a
  certificate covering only the main host, Caddy tries to obtain one for the
  reader host.
