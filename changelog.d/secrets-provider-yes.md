### Changed
- Session sensitivity: an external provider's own `yes` on `secrets` now counts, alongside Agnes's built-in secret scan. A provider's `no` never overrides a `yes` from the scan.
