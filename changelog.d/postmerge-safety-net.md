### Internal
- A post-merge safety net: an hourly weekday run of the full suite on `main`'s head (skipped when it already passed there), automatic bisect of the failing tests to the culprit merge, and a revert PR plus a `[post-merge] main red` issue for the owner. Dry run until `POSTMERGE_LIVE` is set; see `docs/RELEASING.md`.
