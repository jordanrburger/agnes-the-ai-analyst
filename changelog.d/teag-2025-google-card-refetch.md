### Fixed
- **Admin, Server config, Access no longer logs a failed request when Google group sync
  management is switched off.** Saving the `google_group_source` switch off now refreshes the
  settings first, so the Google group sync card is not asked for again once its switch is off.
