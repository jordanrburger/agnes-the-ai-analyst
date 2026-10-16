# Artifacts

A user publishes a self-contained Markdown or HTML document and gets a stable
link; the document shows up in their artifacts list, keeps numbered versions,
and its content can be read back.

## Sub-features

- `artifact-create-cli` publishes a Markdown file as version 1.
- `artifact-list` shows the new artifact in `/artifacts` and in `artifact list`.
- `artifact-content` reads the stored version back.
- `artifact-reader` opens the share link on the reader host.

## How to get to it (user POV)

- `agnes artifact create --markdown <file> --title <title>` in a terminal.
- The `New` button on `/artifacts`.
- The share link `https://<artifacts host>/p/<id>` the CLI prints.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. Launch already enabled Artifacts (local object store, host
  `artifacts.localhost`); nothing else is needed.

- **Publish.** Write `# Verify probe` to `<evidence>/source.md`, then run
  `cli artifact create --markdown <evidence>/source.md --title "Verify probe"
  --no-design-system`. Exit `0`; stdout `id=<id> title='Verify probe'
  head_version=1` and the link `https://artifacts.localhost/p/<id>`.
- **List, CLI.** `cli artifact list --json`. The array holds one object with
  `"title": "Verify probe"` and the same `id`.
- **List, browser.** Navigate to `http://127.0.0.1:9100/artifacts`. `find
  "Verify probe"` returns `link "Verify probe"`, `button "Watch Verify
  probe"`, `button "Actions for Verify probe"`; the card reads `Draft · You ·
  Private`.
- **Content.** `curl http://127.0.0.1:9100/api/artifacts/<id>/content`.
  `"title":"Verify probe"`, `"version":1`, `"representation":"author_markdown"`.
- **Side effect.** `find <run dir>/state/artifacts -name source.md` lists
  `.../artifacts/<id>/v1/source.md`.

## Gotchas

- `artifact-reader` is not drivable locally: the reader host's sign-in
  handoff always returns to `https://artifacts.localhost/_handoff`, and
  nothing serves TLS there, so the browser lands on a connection error. Prove
  content through `artifact-content` and report `artifact-reader` as
  unreachable locally; drive it on a deployed instance.
- `curl` of the share link answers `401` (no reader session), not the document.
- `find` straight after `navigate` can return no match while the list is
  still loading; wait a second and repeat.
- Without `server.public_url` the reader host answers `503
  artifacts_handoff_unconfigured`; launch sets it.
