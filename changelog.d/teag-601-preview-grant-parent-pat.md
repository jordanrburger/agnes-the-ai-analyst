### Fixed
- **A data-app preview credential is now refused once the token that requested it is revoked or expires.**
  A preview credential minted with a personal access token through
  `POST /api/data-apps/{slug}/preview-grant` kept opening the app for up to
  30 minutes after that token was revoked or expired. The preview credential
  now records the token that minted it, and every later request or new
  WebSocket connection made with it is refused as soon as that token is
  revoked (by its owner, an admin, or a Cowork setup-token revoke) or expires.
  A WebSocket connection opened before the revoke stays open until it closes,
  as for any other credential. A minted data-app git credential now also ends
  when its parent token expires, not only when it is revoked (TEAG-601).
