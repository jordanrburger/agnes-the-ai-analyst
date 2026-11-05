### Added
- **Admins see which uncovered tables the semantic auto-draft sweep cannot read, and can let it read them.**
  With the `semantic_drafter_access` switch on, `GET /api/admin/semantic-coverage` and
  `agnes admin semantic coverage tables` mark each such table with the reason: it is in no Data Package, or
  its Data Package is not granted to the drafter. `agnes admin semantic coverage grant-drafter TABLE_ID…`
  (`POST /api/admin/semantic-coverage/drafter-access`) grants the `Semantic drafter` system group, whose only
  member is the identity the sweep runs as, the smallest Data Package holding each table, so the next sweep
  drafts it. The semantic layer page's Health tab lists these tables with a confirmed Grant button, and
  `/admin` shows them under Needs fixing. The grant is audited as `semantic_drafter.access_grant` and can be revoked on the Access page.

### Fixed
- **Internal usage tables (`agnes_sessions` and the other `agnes_*` tables) are no longer reported as
  missing semantic coverage, and the auto-draft sweep never picks them.**
