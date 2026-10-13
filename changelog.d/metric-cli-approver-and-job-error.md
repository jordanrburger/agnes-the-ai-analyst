### Fixed
- `agnes catalog --metrics --show` names the person who approved a metric by email instead of an internal user id.
- `agnes admin metrics approve --expected-hash` and `approval-preview` now say which hash to pass: the metric-only hash, which stays valid after the contract is edited.
- A job that failed and was then retried no longer shows the previous attempt's error while it is running or after it completes.
