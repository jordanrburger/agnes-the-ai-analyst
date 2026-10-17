### Fixed
- **Superseded images no longer fill a VM's boot disk.** The auto-upgrade tick
  now removes images of the Agnes app, the kai-agent engine and the dispatcher
  that are no longer configured and that no container uses — the previous
  release tag left behind after a tag change, the previous engine image left
  behind after an engine bump. Before, only untagged images were removed, so
  each such change left 1.7–3.7 GB on the 30 GB boot disk. Data-app runtime
  images and every other repository are never touched.
