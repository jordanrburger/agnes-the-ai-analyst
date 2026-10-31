### Fixed
- **A hosted data app no longer inherits the cache of a deleted app with the
  same slug.** Deleting an app or a draft now removes its
  `agnes-dataapp-cache-<slug>` volume, and the apps runner reuses an existing
  cache volume only for the app that created it; a volume left behind by an
  earlier delete is wiped before the next app with that slug starts. Apps
  deployed before this release rebuild their package cache once on their next
  deploy.
