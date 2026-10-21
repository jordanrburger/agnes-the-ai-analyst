### Fixed
- **Hosted data apps deploy again on a role-split instance.** An app container
  cloned its repository from, and sent its Agnes API calls to, a hardcoded
  `http://app:8000`, which nothing answers once the split retires the `app`
  service, so every deploy failed with `app_failed_to_start`. The address is
  now `data_apps.internal_url` (default unchanged), editable in
  `/admin/server-config` and read on every deploy and wake; see `docs/DEPLOYMENT.md#multi-process`.
