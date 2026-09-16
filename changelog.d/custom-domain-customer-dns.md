### Fixed
- **`docs/DEPLOYMENT.md` covers a custom domain on a DNS zone someone else
  runs, and the domain-migration steps now say that a stale `SERVER_URL`
  breaks password-reset and setup links.** The migration section also
  describes the recreate path on module-provisioned VMs, and
  `config/.env.template` and `docs/auth-microsoft-oauth.md` no longer claim
  that `SERVER_URL` builds OAuth callback URLs.
