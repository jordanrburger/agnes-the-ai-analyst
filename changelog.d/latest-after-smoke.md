### Internal
- `tag-release.yml` gives the Latest badge only to a release whose tag has a
  `release.yml` run with a passed `smoke-test`, and decides it after waiting
  for the run it dispatched on the tag; a version whose image failed its smoke
  test never takes the badge, and the run that cut it fails.
