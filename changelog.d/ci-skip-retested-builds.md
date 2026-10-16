### Internal
- CI no longer re-runs work a merge-queue commit already passed: `frontend-gates` skips a push to `main` whose merge-group run succeeded, and `release.yml` builds no image for the merge queue's temporary `gh-readonly-queue/*` branches or for Dependabot branches.
