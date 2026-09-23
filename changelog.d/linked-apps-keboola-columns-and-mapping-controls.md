### Fixed
- **Linked apps: a Keboola project's data apps now link with no configuration, and a read that could link nothing says so.** The
  Keboola MCP server's `get_data_apps` rows key each app by `configuration_id` (with `data_app_id` as the other identity)
  and carry no `id` and no `name`, so the projection's zero-configuration guesses dropped every row and "Read the app list"
  reported *The server listed no apps* over a project full of them — the `skipped` count the response carried was only
  rendered under the app rows, and with every row skipped there were none. The Keboola adapter now guesses
  `configuration_id` (then `data_app_id`) for the id — `configuration_id` first, deterministically, because the slug is
  derived from it — and derives the name from the app's hosted URL (`https://<slug>-<data_app_id>.hub.<stack>`) when the
  lister carries none, instead of leaving every row nameless behind a `kbc-<id>-<hash>` slug. That name is lossy
  (lowercase, punctuation gone). A read whose rows were all skipped now says how many were
  listed, that none could be read, and which columns were on offer, in the panel and (as a count) in the standalone page's
  preview — also on a re-read, where the rows an earlier read catalogued stay listed and are said to be from that read. An explicit `projection_map` still wins whenever it names a column. **Moving the app id to another column
  re-keys the apps** — so an instance that mapped `data_app_id` and then clears the mapping gets `configuration_id`
  rows: the old rows are hidden with their grants and the new ones need granting again. The panel now says so.
- **The column mapping is reachable again in the Publish apps panel.** #1373 let an admin choose which columns carry an
  app's id, URL and name after a fetch; the shared panel that replaced the standalone wizard kept the map in the API and
  dropped the controls, so the only way to set one became a hand-written `PUT …/projection-map`. When a read skipped rows
  the panel now offers one select per field over the columns the tool actually emitted (`auto` keeps the guess), saves the
  choice on the tool, and reads the list again so its effect is what you see. As the retired builder did, it is an escape
  hatch and not a step: a read that linked everything, with no mapping stored, shows no controls; while a mapping is
  stored they stay, so a wrong one can be seen and undone. A stored column the tool no longer emits is shown as such
  instead of reading "auto". Same panel in the MCP builder and on `/admin/linked-apps`.
- **Publish apps no longer acts on a list that is being rewritten.** A mapping save can re-key the apps, so publishing while
  the save and its re-read were in flight granted slugs the re-read was about to hide and still reported success. The
  panel now reports when it is reading or saving, both hosts hold Publish and Done while it is, and `publish()` itself
  refuses. A read or a save that outlives a change of server or lister is discarded instead of installing its columns
  and mapping under the new one. An upstream that answers with an empty list while earlier apps are still catalogued is
  now said to be empty, rather than showing those apps as a current "1 of 1".
