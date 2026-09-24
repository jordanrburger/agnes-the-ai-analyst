### Removed
- **`agnes server` (`status`/`logs`/`restart`/`deploy`/`rollback`/`backup`) is gone.**
  It was a thin `subprocess`/`shell=True` wrapper around `docker compose`
  (`deploy`/`rollback` shelled out to Kamal, which no workflow or infra module in
  this repo uses) that only worked when run directly on the server host with
  Docker access — no script installs the CLI there, and it carried no RBAC gate,
  no confirmation before `restart`, and no warning that it was local-shell-only
  rather than a remote admin operation. `agnes diagnose` and the `troubleshoot`
  skill now point at the `docker compose` commands directly instead. The Kamal
  config that shipped in the image (`config/deploy.yml`,
  `config/deploy.staging.yml`) goes with it.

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
  is unaffected, and so is resending the stored value or clearing a field. Line
  breaks do not count as a change: the editor's text inputs strip them, so a
  multi-line value (the way `config/instance.yaml.example` writes a logo) comes
  back flattened on every save; that is not an edit, and the stored value is kept
  as it was. Automation that applies one of these leaves without the flag now
  gets the 400.

### Fixed
- **Four more ways a config value reached other people in a form that HTML
  escaping cannot fix are closed at the sink.** `instance.brand` was spliced into
  the subtitle of `/mcp-connect` (open to any signed-in user),
  `/admin/data-sources` and `/admin/mcp-sources` and rendered raw; it is now
  escaped there, as it already is on `/home`. `instance.privacy_policy_url`, a
  link on the pre-auth `/login` page and in every footer, may not use a script
  scheme (`javascript:`, `data:`, `vbscript:`, ...): such a value is refused when
  saved (422) and ignored when it comes from the environment; `http(s):`,
  `mailto:` and relative links are fine. A `theme.*` value is written into a
  `<style>` block, which does not decode the entities escaping produces, so an
  escaped quote (`&#39;`) ends the declaration and what follows becomes a
  declaration of its own: a value with a quote, `&`, `;`, braces, `<`, `>`, `@`,
  a backslash, a comment, `url(` or `expression(` is refused when saved and
  skipped when rendered. A quoted font family therefore never worked; write
  `Inter, system-ui, sans-serif`. A trailing `;` is dropped, not refused.
  `instance.workspace_dir`, which the install guide pastes into `mkdir -p
  ~/<name>`, may not carry shell syntax (quotes, `;`, `&`, `|`, `<`, `>`, `$`,
  backticks, backslashes, slashes); spaces and parentheses stay allowed, and
  anything else falls back to the name derived from the brand. Only a value a
  save changes is checked, so one that is already stored never blocks an
  unrelated save.
