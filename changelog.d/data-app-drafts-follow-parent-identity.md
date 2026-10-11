### Fixed
- **A hosted data app's draft preview now reads data as the same identity as the app itself.** A draft used to
  always run as the app's service identity, so an app reading a passthrough-enforced table showed no data in its
  preview (`403 principal_unresolvable`). A draft now inherits its parent's data identity when created and follows
  later changes to it; changing the parent's identity redeploys its reachable drafts and reports each outcome under
  `redeploy.drafts` on the `PATCH` response. A draft mid-deploy (busy) keeps its previous identity and is reported
  `busy` so the `PATCH` can be repeated.
