### Internal
- **Every third-party GitHub Action is pinned to a full commit SHA.** All
  `uses:` references under `.github/workflows/` moved from mutable tags
  (`@v7`) to `owner/repo@<40-char-sha> # vX.Y.Z`, so a moved upstream tag can
  no longer run with a workflow's `packages:write` / `contents:write` token or
  its secrets. Dependabot keeps the SHA and the version comment current.
  `tests/test_workflow_action_pins.py` rejects any new non-SHA reference
  (local `./` actions and `docker://` images are exempt).
