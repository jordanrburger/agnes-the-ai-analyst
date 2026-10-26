### Added
- **Admins can see how often every artifact and app is opened.** With the rollout switch
  `open_counts` (`features.open_counts`) on, every artifact and hosted app counts its opens
  whatever its owner's tracking setting, and the counts (opens and distinct people) are shown
  to everyone who can see the item in the artifacts list, the apps list and the admin apps
  list. Reader names stay where they were: the Access analytics readers and the app Usage
  viewers list only opens recorded while the owner's tracking was on.

### Fixed
- **Opening an artifact is now audited.** A signed-in reader opening an artifact on the
  artifacts host writes `artifact.view` (at most once per person and artifact per 15
  minutes), and a visitor of an app served under `/apps/<slug>/` writes `data_app.access`
  as a subdomain visitor already did. Before, neither left an audit row.
