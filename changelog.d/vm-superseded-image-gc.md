### Fixed
- **Superseded images no longer fill a VM's boot disk.** The auto-upgrade tick
  now removes images of the Agnes app, the kai-agent engine and the dispatcher
  that no setting in `/opt/agnes/.env` names and no container uses, such as the
  previous release tag after a tag change or the previous engine image after an
  engine bump. Before, only untagged images were removed, so each such change
  left 1.7–3.7 GB on the 30 GB boot disk. Only images with a single tag are
  removed, so Docker itself refuses one a container uses. Data-app runtime
  images and every other repository are never touched.
