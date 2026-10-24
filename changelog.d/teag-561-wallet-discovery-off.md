### Fixed
- **Service discovery no longer reports an outage while the wallet is off.**
  `GET /api/v1/wallet/services` (`agnes wallet discover`, `wallet_discover`)
  answered `503 discovery_unavailable` on an instance whose `wallet` switch is
  off and whose catalog was never synced; it now answers `404 wallet_disabled`
  in the route's usual `{error, detail}` body. A catalog copy synced earlier is still searched
  while the switch is off, and an instance with the wallet on keeps `503
  discovery_unavailable` until its first sync.
