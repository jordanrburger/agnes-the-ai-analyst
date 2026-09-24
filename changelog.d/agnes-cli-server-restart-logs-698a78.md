### Removed
- **`agnes server` (`status`/`logs`/`restart`/`deploy`/`rollback`/`backup`) is gone.**
  It was a thin `subprocess`/`shell=True` wrapper around `docker compose`
  (`deploy`/`rollback` shelled out to Kamal, which no workflow or infra module in
  this repo uses) that only worked when run directly on the server host with
  Docker access — no script installs the CLI there, and it carried no RBAC gate,
  no confirmation before `restart`, and no warning that it was local-shell-only
  rather than a remote admin operation. `agnes diagnose` and the `troubleshoot`
  skill now point at the `docker compose` commands directly instead.

### Changed
- **BREAKING** Changing one of the `instance` leaves that are raw markup by
  design now needs the same confirmation as `auth` and `server`. `logo_svg`,
  `logo_mark_svg`, `support`, `overview` and `custom_scripts` are rendered
  unescaped for everyone (`logo_svg` and `support` on the pre-auth `/login` page
  too), live, with no restart — but a save touching them went through with no
  confirmation and no distinct audit signal. `POST /api/admin/server-config`
  now answers 400 until `confirm_danger: true` is sent (`agnes admin config apply
  --confirm-danger`, or the dialog in `/admin/server-config`), and the audit row
  records `danger_fields`. The gate is per leaf, not per section, and fires only
  on an actual change to a non-empty value: the editor resends every leaf of the
  section it saves, so a routine edit to `instance.name`, `subtitle` or `theme`
  is unaffected, and so is resending the stored value or clearing a field.
  Automation that applies one of these leaves without the flag now gets the 400.

### Fixed
- **Three more ways a config value reached other people unescaped are closed at
  the sink.** `instance.brand` was spliced into the subtitle of `/mcp-connect`
  (open to any signed-in user), `/admin/data-sources` and `/admin/mcp-sources`
  and rendered raw; it is now escaped there, as it already is on `/home`.
  `instance.privacy_policy_url`, a link on the pre-auth `/login` page and in
  every footer, must be an `http(s)` URL or a site-relative path, so a
  `javascript:` value is refused when saved (422) and ignored when it comes from
  the environment. A `theme.*` value is written into a `<style>` block; one that
  can end its CSS declaration (`;`, braces, `<`, `>`, `@`, a backslash, a
  comment, `url(`, `expression(`) is refused when saved and skipped when
  rendered.
