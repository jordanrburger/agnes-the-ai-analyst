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
- **A session-file download link created with a personal access token now stops working once that token is revoked or expires.**
  `POST /api/v1/sessions/{session_id}/files/link` called with a PAT returned a
  link that kept serving the file for its whole lifetime (600 seconds by
  default, up to 24 hours) after the PAT was revoked. Such a link now answers
  404 as soon as the token that created it is revoked or expires. Links created
  from the web chat or delivered to Slack are unchanged (TEAG-601).
