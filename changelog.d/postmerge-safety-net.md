### Internal
- A post-merge safety net: an hourly weekday run of the full suite on `main`'s head (skipped when it already passed there), automatic bisect of the failing tests to the culprit merge, and a revert PR for it. It posts to Slack only when the state of `main` changes (turned red, bisect result, green again). Dry run until `POSTMERGE_LIVE` is set; see `docs/RELEASING.md`.
