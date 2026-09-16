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
- **The daily cut deliberately does NOT arm auto-merge.** Auto-merge is a
  standing instruction to merge whenever the gates pass, and `main` does not
  dismiss reviews on push, so a force-push after approval would inherit both.
  `release-cut-approve.yml` queues the PR itself, in the run that verified it,
  against the commit it verified. The cut PR's own body, the `release-cut` label description and the
  release agent's instructions were all rewritten to match, instead of still
  telling operators to merge by hand and dispatch the tag themselves.
- **A new `release-cut-approve.yml` approves the cut**, so the release needs
  nobody at all. A cut is a *generated* diff with a known shape, so it is
  checked structurally rather than trusted: the workflow approves only an
  open, non-draft `release-cut` PR authored by `github-actions[bot]` on a
  `release-cut/vX.Y.Z` branch **whose CONTENT
  `scripts/ci/verify_release_cut.py` confirms is a cut** — the version moves
  upward and nothing else differs in `pyproject.toml`, `server.json` or
  `uv.lock`, with `changelog.d/` deletions only. A path allowlist alone was
  the first version's flaw: `pyproject.toml` and `uv.lock` have to be on it,
  so a writer force-pushing the open cut branch could keep every path allowed
  and still add a dependency or repoint a locked package. It approves with its own secret, the `devin-bridge`
  environment's `RELEASE_CUT_APPROVE_TOKEN` (deliberately not the Devin
  bridge's — the two approvers need opposite identities, so sharing one breaks
  whichever it does not suit), because GitHub will not let an account
  approve its own pull request; **without that secret it does nothing and says
  so**, and the cut needs one human approval exactly as before. Approval is
  not merge: the queue still builds and tests `main` + the PR. The approval covers a
  **commit**, not a pull request: it is granted with an explicit `commit_id`,
  every poll withdraws it the moment the head differs, and the cut is queued
  in the same run that verified it so the queue entry pins that commit.
  `daily-cut.yml` therefore does not arm auto-merge, which would be a standing
  instruction a later force-push inherits along with the approval. Every
  failure — a review lookup, the verifier, a dismissal — fails the run rather
  than leaving a live approval on content nothing checked. The gate also requires the diff to BE a cut: `pyproject.toml` and
  `CHANGELOG.md` must both move, so neither an empty diff, a CHANGELOG-only
  one, nor a version-fields-only one passes by vacuity (each per-file rule
  fires only when that file changed). The identity checks match the
  documentation rather than approximating it — the author'"'"'s `__typename` must
  be `Bot`, and the branch must be `release-cut/vX.Y.Z` exactly. `docs/RELEASING.md` carries the
  four-step setup.
- **Releases are serialized.** `tag-release.yml` had no concurrency group,
  which was harmless while it was dispatch-only but not once it fires on every
  cut: two overlapping runs each decide the "Latest" badge from the tags
  present in their own checkout, so an older run finishing second would take
  the badge from a newer release. Deciding it before creating the release is
  not atomic with creating it, and neither is comparing atomic with editing —
  a run can read the tags, pause while a newer release claims the badge, then
  resume and take it back with a stale answer. Every release is now created as
  not-latest and a separate, serialized `reconcile-latest` job asks *which
  published release is highest* rather than *am I highest*, re-reading
  immediately before it writes. That question cannot go stale, so every
  interleaving lands on the higher version. Its concurrency group is keyed per release rather than
  workflow-wide: an Actions group holds one running and one pending run and a
  new run REPLACES the pending one, so a single group would have let an
  unrelated `pyproject.toml` push evict a queued release, which would then
  never be tagged or published at all.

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
