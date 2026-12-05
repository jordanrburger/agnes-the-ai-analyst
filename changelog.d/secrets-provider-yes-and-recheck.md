### Changed
- Session sensitivity: a provider's own `yes` on `secrets` now counts, alongside Agnes's built-in secret scan. A provider's `no` never overrides a `yes` from the scan.
- Session sensitivity: raising the `secrets` action to `restrict` or `erase` now checks earlier sessions that have no `secrets` answer yet, once, on the next rating run, without calling the provider.
