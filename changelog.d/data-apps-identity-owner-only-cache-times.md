### Changed

- Only an app's owner or an Admin can change its data identity; a collaborator is refused in both directions (403 `collaborator_cannot_change_data_identity`), and the app page no longer offers them the change.
- The Files caching control on an app's page is now a list of times (off, 10 minutes, 15 minutes, 30 minutes, 1 hour, 2 hours) or a custom time in minutes or seconds, at most 24 hours, instead of a number of seconds.
