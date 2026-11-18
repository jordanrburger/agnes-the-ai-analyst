### Changed
- **Directory sync reads each identity provider once and says plainly when a permission is missing.** Group sync
  writes the profile it already reads; the company-wide pass runs on the Group Source's own clients, so Google
  works keyless; the Sync tab, the Directory banner, the group-source pages, `agnes admin directory sync status`
  and `admin_directory_sync_status` name the permission, where to grant it and what is missing without it. See
  [Directory](/documentation/admin-directory).
