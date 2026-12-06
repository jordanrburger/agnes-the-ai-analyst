### Changed
- Session sensitivity: a provider's own `yes` on `secrets` now counts, alongside Agnes's built-in secret scan. A provider's `no` never overrides a `yes` from the scan.
- Session sensitivity: raising the `secrets` action to `restrict` or `erase` now checks earlier sessions that have no `secrets` answer yet, once, on the next rating run, without calling the provider.
- Session sensitivity: two new settings pace the re-decide after an action changes: `session_analysis.sensitivity.redecide.max_per_run` (stored ratings one rating run re-decides or scans, default 50000, 0 means no limit) and `redecide.pause_ms` (pause between pages of 200, default 0). The next run continues where the last stopped. Erasure of sessions not re-decided yet waits until the wave reaches them.
- Session sensitivity: the rating run and the erase sweep no longer read the whole session classification table when there is nothing to re-decide or erase (two new indexes; on a table over a million rows the startup migration skips them and logs the statement to run by hand).

### Fixed
- Session sensitivity: a session restricted by an old provider `secrets` answer now follows a raised `secrets` action once a provider confirms it again, sessions rated with no categories, or missing a newly required one, are scanned for secrets too and follow a later raise to `erase`, content rated while `secrets` was `off` is scanned once the action applies again, and the rating a scan replaces stays in the rating history.
- Session sensitivity: retention no longer erases a session whose decision was made under actions or built-in thresholds that have since changed; it waits until the session is re-decided under the current ones. The rating run and the threshold re-decide no longer overwrite each other's changes.
