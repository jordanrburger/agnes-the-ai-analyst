### Changed
- **The release tags and publishes itself.** `tag-release.yml` was
  dispatch-only, so at this repo's throughput the tag, the GitHub Release and
  the `server.json` publish to the MCP registry simply did not happen — nobody
  was going to run a workflow by hand after every cut. It now also triggers on
  a push to `main` touching `pyproject.toml`, and a new `detect` job proceeds
  only when that push actually changed the version, so an unrelated dependency
  or tool-table edit is a no-op. It tags `github.sha` rather than main's HEAD,
  so a PR merging seconds after the cut cannot make it tag the wrong commit.
  Manual dispatch still works and stays the repair path.
- **The daily cut arms auto-merge on its own PR**, so the cut enters the merge
  queue the moment its approval lands instead of waiting for a second human
  action. Approving that PR is now the only manual step in the whole release;
  `docs/RELEASING.md` records why it cannot be automated today and the two
  repository-settings changes that would remove it. The cut PR's own body, the
  `release-cut` label description and the release agent's instructions were all
  rewritten to match, instead of still telling operators to merge by hand and
  dispatch the tag themselves.
- **Releases are serialized.** `tag-release.yml` had no concurrency group,
  which was harmless while it was dispatch-only but not once it fires on every
  cut: two overlapping runs each decide the "Latest" badge from the tags
  present in their own checkout, so an older run finishing second would take
  the badge from a newer release. It now runs under one repository-wide group
  (`cancel-in-progress: false` — a half-finished release must finish) and
  re-fetches tags immediately before that comparison.

### Internal
- **CLAUDE.md's dev setup installs the extras the test lanes need** —
  `extraction` and `session-analysis`, which the image already installs.
  Without them ~31 tests fail locally with `extraction_dependencies_missing`
  while CI is green, which reads as a broken diff.
- **CLAUDE.md's test-lane snippet now activates the venv.** `.venv/bin/pytest`
  alone is not enough: some tests shell out to host scripts that ask whichever
  `python3` is on `PATH` for PyYAML, so without activation
  `tests/test_startup_chat_egress_profile.py` fails locally for environment
  reasons while CI is green. The unrelated-failure guidance also no longer
  suggests a bare `git stash`, which is unsafe with the shared stash stack
  across worktrees.
