### Changed
- **Admins can change how many apps one person may own.** The limit (`data_apps.max_apps_per_user`,
  default 3) is now a setting in Admin → Server settings → Hosted apps, "Apps per person", and applies
  without a restart. Before, it could only be set in `instance.yaml`, and the settings API refused it.
