### Fixed
- **A private marketplace can now live on Bitbucket or GitLab, not just GitHub.**
  The Basic-auth username git sent for token auth was hard-coded to GitHub's
  `x-access-token`, so a private repo on any host that validates it 401-ed on
  every sync. Name the username the host wants in the registered URL —
  `https://x-token-auth@bitbucket.org/ws/repo.git` (Bitbucket access token),
  `https://oauth2@gitlab.com/group/repo.git` (GitLab), an account email for a
  Bitbucket API token — and Agnes strips it back off before git sees the URL, so
  nothing lands on argv or in `.git/config`. GitHub rows need no change. See
  [`docs/marketplace.md`](docs/marketplace.md) for the full table.

### Changed
- Registering a marketplace URL with a password in it (`https://user:secret@…`)
  is now refused with a 400 pointing at the access-token field. The URL is
  persisted verbatim into the registry row, the audit log and the admin table,
  so a secret there sat in the clear; the token field stores it outside the
  database instead.
