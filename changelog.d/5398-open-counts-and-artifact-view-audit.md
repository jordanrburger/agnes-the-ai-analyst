### Added
- **Every artifact and app can show how often it was opened.** With the rollout switch
  `open_counts` (`features.open_counts`) on, every artifact and hosted app counts its opens
  whatever its owner's tracking setting, and the counts (opens and distinct people) are shown
  to everyone who can see the item in the artifacts list, the apps list and the admin apps
  list. Reader names stay where they were: the Access analytics readers and the app Usage
  viewers list only opens recorded while the owner's tracking was on.

### Fixed
- **Opening an artifact is now audited.** A signed-in reader opening an artifact on the
  artifacts host writes `artifact.view` (at most once per person and artifact per 15
  minutes in each server process), and a signed-in visitor of a hosted app writes
  `data_app.access` under `/apps/<slug>/` and with a personal access token on the app's
  subdomain too, as a browser visitor on the subdomain already did. Before, these opens
  left no audit row.
- **An admin's view-as open no longer counts as a read by the person viewed as**, on
  artifacts and hosted apps.
