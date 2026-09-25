### Internal
- **Repository housekeeping runs itself.** A weekly branch sweep deletes the
  branch of a PR merged or closed more than 7 days ago, restorable from the PR
  page; a branch with no PR, an open PR, or commits added after its PR closed
  is never touched. A daily job labels a PR `stale` after 14
  idle days and closes it 7 days later unless it is updated or labelled
  `pinned`. Dependabot now uses the `uv` ecosystem, so it updates `uv.lock`
  (the `pip` ecosystem never did), waits 7 days before proposing a freshly
  published version, and groups minor/patch bumps into one PR.
- The tag-triggered `keboola-deploy.yml` image workflow is removed. It had not
  run since May; deployments go through the release channels. Images it already
  published stay in the registry.
