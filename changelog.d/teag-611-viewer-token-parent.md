### Fixed
- **Revoking a personal access token now also ends the data-app viewer tokens
  minted from it.** A hosted app in viewer mode receives a ten-minute data
  token per request. When the request was authenticated by a PAT, or by an
  in-chat preview credential minted from one, that token now names those
  credentials and is refused as soon as any of them is revoked, deleted or
  expired, instead of staying valid for the rest of its ten minutes.
