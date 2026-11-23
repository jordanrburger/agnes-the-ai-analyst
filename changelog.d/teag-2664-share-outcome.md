### Added

- **Share says who will get an artifact's live data and saves everyone it can.** When live data runs under a service account, the Share dialog of an artifact shows beside each person whether they will see the data or need data approval, and says once what blocks the data for everyone. Saving adds the people the account may serve, keeps the others' access unchanged and lists them with what to do. `agnes artifact share --check` and `--skip-uncovered`, MCP `artifact_share_check` and `artifact_share(skip_uncovered=...)`, and `POST /api/sharing/artifact/{id}/outcome` do the same; without the flag one such person still refuses the whole change.
- **Artifact access requests say what approving gives.** Approve is disabled with the reason when the requester needs data approval, and warns when the live data is blocked for everyone.

### Changed

- **The Share dialog of an artifact no longer overwrites someone else's change.** If the sharing changed meanwhile, or the answer to a save was lost, it reloads what is saved, keeps your changes and asks you to save again.
