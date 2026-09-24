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
  records `danger_fields`, and so does the response, which `agnes admin config
  apply` now reads to say which leaves it treated as changed. The gate is per
  leaf, not per section, and fires only
  on an actual change to a non-empty value: the editor resends every leaf of the
  section it saves, so a routine edit to `instance.name`, `subtitle` or `theme`
  is unaffected, and so is resending the stored value or clearing a field. The
  comparison is exact, line breaks included, because in a script a newline ends
  a `//` comment. The editor's text inputs cannot carry line breaks, so it now
  sends a multi-line value it did not touch (the way `config/instance.yaml.example`
  writes a logo) back exactly as it was stored, instead of flattened.
  Automation that applies one of these leaves without the flag now gets the 400.
- **BREAKING (rare)** An `instance.workspace_dir` (or
  `AGNES_WORKSPACE_DIR_NAME`) with a space, a parenthesis or any character other
  than ASCII letters, digits, `.`, `_` and `-` (at most 64, starting with a letter
  or digit) is no longer used: the name derived from the brand is used instead, and a
  warning names the value once. The install guide prints the folder name
  unquoted inside `mkdir -p ~/<name>`, `cd ~/<name>` and a `yolo()` function it
  tells the analyst to append to `~/.zshrc`; a space splits the word there, and in
  zsh a parenthesis is enough to run code (`.(e:cmd:)` is a glob qualifier). A
  value that cannot be used is also refused when saved (422).

### Fixed
- **Four more ways a config value reached other people in a form that HTML
  escaping cannot fix are closed at the sink.** `instance.brand` was spliced into
  the subtitle of `/mcp-connect` (open to any signed-in user),
  `/admin/data-sources` and `/admin/mcp-sources` and rendered raw; it is now
  escaped there, as it already is on `/home`. `instance.privacy_policy_url`, a
  link on the pre-auth `/login` page, in every footer and the target `/privacy`
  redirects to, must be an `http(s)` URL or a relative link: `javascript:`,
  `data:`, `mailto:`, `ftp:` and every other scheme are refused when saved (422)
  and ignored when they come from the environment. A `theme.*` value is written
  into a `<style>` block, which does not decode the entities escaping produces,
  so an escaped quote (`&#39;`) ends the declaration and what follows becomes a
  declaration of its own: a value with a quote, `&`, `;`, braces, `<`, `>`, `@`,
  a backslash, a comment, `url(` or `expression(` is refused when saved and
  skipped when rendered. A quoted font family therefore never worked; write
  `Inter, system-ui, sans-serif`. A trailing `;` is dropped, not refused. These
  checks apply to a value a save changes, so one that is already stored never
  blocks an unrelated save; the page skips it at render.
