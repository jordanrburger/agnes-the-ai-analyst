### Fixed
- **"Check again" on an MCP source no longer flips the tool switches.** A re-probe
  rebuilt every switch from the server's read-only hints. On a server that sends
  none, every registered tool went Off on the edit page and Save then disabled
  them; a registered tool the admin had disabled came back On when the probe said
  read-only, and Save re-enabled it with its old grants; and on the create page an
  admin's own Off was reverted to On before Register granted it. A tool now keeps
  its switch, a tool new to the source still arrives off unless the server marks it
  read-only, switches are not carried to another connection, and Save leaves a
  registered tool that the probe no longer lists alone instead of disabling it
  without showing it.
- **Registering a tool the source already has updates that row.** The register
  form on an MCP source's page sent every tool as a new row under
  `<source>__<name>`, so re-registering a row the page had made failed with
  `tool_id_exists`, and a row registered another way (the `agnes admin mcp` CLI,
  the API) got a second row for the same upstream tool. It now updates the
  existing row in place under its own id. It starts the form from the row's
  exposed name instead of the page's suggestion, so agents that call the tool by
  name do not lose it; it does not change whether the row is enabled; and it only
  tightens `mutating`, and only when the upstream itself declares a write. The
  page also refuses a save that would put two tools on one exposed name. That
  includes swapping two names and renaming into a name another tool in the same
  save is giving up: the requests go out one at a time, and a failure between
  them would leave two rows on one name. Save such renames one at a time, through
  a temporary name for a swap. It refuses a materialized tool whose exposed name
  is not a safe table name too, which the sync engine would drop silently (the
  suggested name is now always a safe one), and its registered-tools table marks
  a disabled row and does not offer to run it.
- **Tools registered from a source's page are no longer registered as reads unless
  the upstream declared them read-only.** The page never sent `mutating`, so the API
  defaulted it to false and a write tool was a plain read for every grant. The
  builder and the CLI already treat a tool that declares nothing as mutating, and
  the CLI does the same for one whose name looks like a write; the page now does
  both. Such a tool is callable only through a grant with `allow_mutating`, and Save
  says so, and keeps the message up long enough to read, when it registers one.
- **`agnes admin mcp source register-suggested` skips a tool the source already
  has under any id.** It compared only its own `<source>.<exposed name>` ids, so a
  tool registered by the builder or the source page was registered a second time.
- **Publish apps no longer offers a disabled lister, and says so.** A read through
  a disabled tool runs nothing and reported a source with no apps. Such a tool is
  no longer offered as the one that lists them, the server row reads "its app
  lister is switched off" instead of "cannot list apps", and
  `POST /api/admin/mcp-sources/{id}/materialize` with `lister: true` refuses a
  disabled tool, with a hint that says to switch it on, before it dials anything.
