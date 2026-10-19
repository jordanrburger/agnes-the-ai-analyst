### Changed
- **Git-marketplace plugins count as skill contributions.** The Activity
  center's weekly new and updated skills now include plugins from git
  marketplaces: new in the week a sync first saw the plugin, updated in the
  week a sync last saw its version string change. Everything a marketplace's
  first sync brings in is its import and is not counted; a marketplace
  registered before this release treats its next sync as that first sync.
  Postgres only (migration `0355_marketplace_first_sync` adds
  `marketplace_registry.first_synced_at` and
  `marketplace_plugins.version_changed_at`).
