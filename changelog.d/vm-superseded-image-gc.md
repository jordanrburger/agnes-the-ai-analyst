### Fixed
- **Superseded images no longer fill a VM's boot disk.** The auto-upgrade tick
  now removes images of the Agnes app, the kai-agent engine and the dispatcher
  that no setting in `/opt/agnes/.env` names and no container uses, such as the
  previous release tag after a tag change or the previous engine image after an
  engine bump. Before, only untagged images were removed, so each such change
  left 1.7–3.7 GB on the 30 GB boot disk. An image is removed by its ID and
  only while it has a single tag, so Docker itself refuses one a container
  uses. Images in any other repository are never touched. A data-app runtime
  or chat sandbox image set in `instance.yaml` or per app is protected only
  while a container uses it, so keep those in their own repository (the
  default); a removed custom chat sandbox image is pulled again by the next
  sandbox only while the app is running, and an app restart without it does
  not start chat.
