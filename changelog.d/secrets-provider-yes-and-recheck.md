### Changed
- Session sensitivity: a provider's own `yes` on `secrets` now counts, alongside Agnes's built-in secret scan. A provider's `no` never overrides a `yes` from the scan.
- Session sensitivity: raising the `secrets` action to `restrict` or `erase` now checks earlier sessions that have no `secrets` answer yet, once, on the next rating run, without calling the provider.

### Fixed
- Session sensitivity: a session restricted by an old provider `secrets` answer now follows a raised `secrets` action once a provider confirms it again, sessions rated with no categories, or missing a newly required one, are scanned for secrets too and follow a later raise to `erase`, content rated while `secrets` was `off` is scanned once the action applies again, and the rating a scan replaces stays in the rating history.
- Session sensitivity: retention no longer erases a session whose decision was made under actions or built-in thresholds that have since changed; it waits until the session is re-decided under the current ones. The rating run and the threshold re-decide no longer overwrite each other's changes.
