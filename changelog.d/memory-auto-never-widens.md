### Fixed
- **Automatic approval no longer widens a group's memory item to the whole organisation.** Under the `auto`
  approval policy, an update the improvement agent proposed for an item kept for one group was written with
  scope `all` and could apply to everyone with nobody looking. The improvement agent now proposes an update in
  the scope its item already has, `auto` sends any widening to a person, and only an admin may approve one
  (`403 widening_needs_admin`); a curator approves the same proposal kept in its group. The review dialog shows
  "Widens: <group> → Everyone" with a one-click "Keep it in <group>", proposals carry `target_scope`, and the
  decision's audit row records `widened_from`. See `docs/corporate-memory-v2.md`.
