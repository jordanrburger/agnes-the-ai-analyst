### Fixed

- **Enabling Artifacts no longer fails when the bucket name is taken elsewhere.**
  `infra/modules/customer-instance` now names the Artifacts bucket
  `agnes-<customer_name>-artifacts-<8 hex>`; the fixed
  `agnes-<customer_name>-artifacts` lived in Cloud Storage's global namespace,
  so any holder of that name failed the apply with a 409. An existing bucket
  keeps its name and is not replaced. See `docs/artifacts.md`.
