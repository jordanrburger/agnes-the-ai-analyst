### Internal
- The release cut no longer waits on the "Approve workflows to run" click.
  GitHub parks the `pull_request` run of a bot-opened PR in
  `action_required`, so the cut's `test` and `docker-build` never reported
  and the merge queue refused it however well approved it was.
  `release-cut-approve.yml` now starts that run itself, on the same commit
  whose content it has just verified as a cut. `RELEASE_CUT_APPROVE_TOKEN`
  needs **Actions: read and write** for this — an integration token cannot
  start a parked run at all. See `docs/RELEASING.md` → *A cut PR's CI
  arrives parked*.
- **Queueing the cut is a person's step, and the docs now say so.**
  `release-cut-approve.yml` used to try `gh pr merge` on every poll, but its
  token never had the Contents write a queue entry needs, so every attempt
  failed and was logged as "checks likely still running". The attempt is
  removed rather than granted: queue the cut with `gh pr merge <N> --merge`
  once its checks are green and the approval names the current head.
- **A cut that stops verifying now actually loses its automatic approval.**
  The verifier's exit status was read after an unguarded command
  substitution, so under `set -e` a rejection ended the whole poll before
  the withdrawal ran — leaving the approval standing and skipping every
  later cut. A cut retargeted away from `main` is now refused and its
  approval withdrawn, since its CI would run another branch's workflows.
