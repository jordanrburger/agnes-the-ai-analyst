### Fixed
- **Enabling Artifacts no longer fails when the bucket name is already
  taken.** The Terraform module's Artifacts bucket is now named
  `agnes-<customer_name>-artifacts-<8 random hex characters>` instead of
  `agnes-<customer_name>-artifacts`, which another deployment with the same
  `customer_name`, a still-restorable deleted bucket, or a third party could
  hold, failing the apply with `409`. An existing bucket keeps its name and is
  not replaced; nothing changes for an instance that already has one.
