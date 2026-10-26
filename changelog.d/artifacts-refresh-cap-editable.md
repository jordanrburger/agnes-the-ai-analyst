### Changed
- **Admins can change the daily refresh cap of artifact live data in
  `/admin/server-config`.** `artifacts.limits.max_refreshes_per_day` (default
  500 per report and day, all readers together, every filtered run included)
  sits next to the filtered-run caps and applies on the next call, with no
  restart and no `instance.yaml` edit; 0 disables it.
