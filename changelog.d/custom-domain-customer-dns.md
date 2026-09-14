### Fixed
- **`docs/DEPLOYMENT.md` now covers a custom domain on a DNS zone someone else
  runs, and no longer credits `SERVER_URL` with OAuth redirects.** A new
  *Custom domain: when someone else holds the DNS zone* section covers proxied
  DNS, renewal as a standing dependency, CAA that must allow both Let's Encrypt
  and ZeroSSL, Caddy's ACME backoff, the apex-vs-subdomain cookie consequence
  for hosted data apps, and Google domain verification. *Migrating to a new
  domain* now says that a stale `SERVER_URL` breaks password-reset and setup
  links, and describes the recreate path on module-provisioned VMs next to the
  live `.env` edit. `config/.env.template` and `docs/auth-microsoft-oauth.md`
  drop the claim that `SERVER_URL` builds OAuth callback URLs.
