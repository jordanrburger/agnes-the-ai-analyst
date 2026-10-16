### Changed
- **The admin sidebar row "Server config" is now "Instance settings", and so are
  the page it opens and every link, toast and message that points there.**
  Admins looking for the instance name or logo read "Server config" as the
  operator's territory and did not open it. The row carried this name once
  (#403) and lost it when the pass that made every sidebar row match its page
  reconciled the two to the older word. The URL `/admin/server-config` and the
  API are unchanged.
