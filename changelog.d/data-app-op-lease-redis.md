### Fixed
- Hosted data apps no longer fail to wake with a `409 Conflict … container name is already in use` error on instances that coordinate through Redis. The per-app operation lock never took effect there, so concurrent wake requests all started a container at once and the one that survived could boot with a revoked git credential.
