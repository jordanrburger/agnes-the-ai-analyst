### Fixed
- **A data-app preview credential now ends with the token that requested it.**
  A preview credential minted with a personal access token through
  `POST /api/data-apps/{slug}/preview-grant` kept opening the app for up to
  30 minutes after that token was revoked or expired. The preview credential
  now records the token that minted it and is refused as soon as that token is
  revoked (by its owner, an admin, or a Cowork setup-token revoke) or expires.
  The same check now also ends a minted data-app git credential when its
  parent token expires, not only when it is revoked (TEAG-601).
