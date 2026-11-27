### Changed
- **Service apps are managed in Admin, and Apps lists one only to the people it is shared with.** A service app
  (a hosted app bound to a service account) now shows in `/apps`, in Artifacts with apps merged in, in
  `agnes app list` and in the MCP tool `data_apps_list` only when it is shared with you, with a group you are in
  or with everyone. Owning it, collaborating on it or being an admin no longer lists it there; its page works as
  before. Where it is listed it keeps its **Service app** mark, and the Type filter is gone from those lists.
  Admins find every service app in Admin › Apps with **Filter → Type → Service app**, a **Service app** mark and
  a link to the account it runs as, under **Apps running as this account** on the service account's page, and
  with `agnes admin apps usage --service` or `admin_data_apps_usage` with `service`
  (`GET /api/admin/data-apps/usage?service=true`, whose rows now carry `service_account`). See
  [Admin guide](/documentation/admin-guide).
- **An admin opens an app from Admin and stays in Admin.** Admin › Apps, Admin › App usage and a service account's
  **Apps running as this account** open an app's page at `/admin/apps/<slug>`: the same page, with Apps lit in the
  admin menu and **Back** to Admin › Apps. An admin who opens a service app that is not shared with them at its
  usual address is taken there; `GET /api/data-apps/{slug}` says so with `opens_in_admin`.
