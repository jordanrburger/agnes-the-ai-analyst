### Fixed
- `POST /api/memory-domain-suggestions` now returns HTTP 409 `duplicate_pending` when the same requester already has a pending suggestion with the same name, instead of adding another copy to the admin queue; resolved suggestions can be submitted again.
