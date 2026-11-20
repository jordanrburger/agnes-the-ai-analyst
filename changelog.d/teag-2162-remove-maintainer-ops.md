### Removed
- **Maintainer access to operating numbers is gone.** The `features.maintainer_ops`
  switch, the seeded `agnes-ops` data package, the seeding of the `Maintainer` group and
  the `agnes_ops_*` tables that people outside Admin could query are removed. A
  value left in an instance's settings is ignored and hidden from `agnes admin
  config export`; a save that sets it is refused. Send `null` to remove a
  leftover value. On upgrade, an instance that ever turned the switch on loses
  the seeded package; the seeded `Maintainer` group is kept with its members and
  becomes an ordinary group an admin can rename or delete. The [ops export](/documentation/ops-export)
  and its `ops_*` views are unchanged.
