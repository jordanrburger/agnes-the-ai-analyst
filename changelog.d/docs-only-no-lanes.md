### Internal
- **CLAUDE.md now says a documentation-only change needs no test lane**, just the
  seconds-long guards that actually cover docs (`verify_syncmap`, the changelog
  and document-link tests). It also records what "documentation-only" means to
  CI, which is narrower than it looks: `scripts/ci/docs_only_change.py` ignores
  `docs/**`, a *root-level* `*.md` and `LICENSE` and nothing else, so the
  `changelog.d/` fragment every user-visible PR must add makes that PR a full
  build regardless — skipping the lane locally is still right, but CI will not
  skip with you.
