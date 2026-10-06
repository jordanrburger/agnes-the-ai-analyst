### Internal
- `tag-release.yml` now tags a release cut that the merge queue lands on
  `main` in one push together with later pull requests. It used to compare the
  version only between the pushed head and its parent, so such a push tagged
  nothing; it now finds the commit that moved the version among every commit
  the push brought (`scripts/ci/find_version_bump.py`) and tags that commit.
