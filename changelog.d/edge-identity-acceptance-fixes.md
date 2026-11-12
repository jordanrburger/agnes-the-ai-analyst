### Fixed
- **Edge identity assertions no longer leak into proxy access logs, and every refusal is traceable.** The shipped Caddy
  configurations now redact the `Cf-Access-Jwt-Assertion` header from their JSON access logs (an operator who configures a
  different assertion header must redact it in every proxy in front of Agnes). A `no_active_account` refusal now records the
  asserted email as `edge_email` next to `edge_subject`, and a call to the private-history read tool through the edge client
  is audited like every other edge call. The edge identity setup guide documents the behaviour measured behind Cloudflare Access.
