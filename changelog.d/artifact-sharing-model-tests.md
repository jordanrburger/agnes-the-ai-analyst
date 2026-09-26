### Fixed
- **Giving "everyone" a Commenter or Editor role on an artifact is now a clear
  refusal instead of a server error.** `everyone` is a sharing scope, not a
  group, so it can only be a Reader; `PUT /api/sharing/artifact/{id}` with
  `levels: {"everyone": "commenter"}` (or `editor`) answers
  `422 invalid_level` and writes nothing.
- **Adding a group to a live-data artifact now checks every group it stays
  shared with.** A group an Admin shared (or a previous owner's) that the
  owner cannot share into is kept by the save, but it was left out of the
  service account's audience check, so an owner could add a group to an
  artifact whose existing sharing the account no longer covered. Such a save
  is now refused with `409 audience_exceeded`, as documented; removing groups
  or people is still never refused.

### Internal
- A model-based test of artifact access control
  (`tests/db_pg/test_artifacts_access_model.py`): a reference model of the
  documented sharing, ownership, trash and live-data audience rules runs side
  by side with the real API over seeded random walks, compares every
  person's effective level, list membership and reader-host level after each
  step, and shrinks a divergence to a minimal sequence of operations.
