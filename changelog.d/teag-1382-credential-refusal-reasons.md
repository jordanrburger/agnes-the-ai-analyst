### Fixed

- Credential refusals return a machine-readable `reason` alongside the REST 401 message. The CLI shows the matching recovery step, and revoked personal access tokens are reported as revoked even after they expire.
