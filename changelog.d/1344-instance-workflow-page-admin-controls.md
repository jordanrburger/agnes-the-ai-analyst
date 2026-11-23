### Fixed
- **Admins can operate an instance workflow from its page.** The workflow page
  now offers an admin Activate, Run now, Start test run, Pause, Resume and
  Deactivate on an instance workflow, as the API already allowed; before, it
  showed these only to the workflow's owner, and an instance workflow is owned
  by the Agnes identity, so the page had no controls at all. The activation
  dialog says the version runs as Agnes, and a pause says an admin paused it.
  Granting the job stays in the CLI. See
  [Admin guide: instance workflows](/documentation/admin-instance-workflows).
