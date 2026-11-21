### Fixed
- **`agnes auth token revoke <name>` no longer reports success while the active token keeps working.** It
  used to pick the first token with that name, even one that was already revoked. It now matches only tokens
  that are not revoked, revokes nothing and lists the candidates when a name or prefix matches more than one,
  and fails instead of saying "Revoked" when every match was already revoked.
