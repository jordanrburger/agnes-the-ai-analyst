### Added
- **Admins can limit how long an owner lets an idle app stay awake, and keep
  pause mode for admins.** Two server settings under Hosted apps: "Longest idle
  time an owner can set" (`data_apps.max_idle_timeout_s`, default 48 hours) and
  "Owners can choose pause mode" (`features.data_app_owner_pause`, default on).
  An admin still sets any value on any app, an app that already has a longer
  time or pause mode keeps it, and the app's Settings tab marks the choices only
  an admin can make. Nothing changes until an admin changes a setting. The API
  answers `403 idle_timeout_above_limit` or `403 admin_required_for_pause`, and
  an app's `sleep_limits` field carries both values.
