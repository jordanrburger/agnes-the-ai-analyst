# Artifacts

A user publishes a self-contained Markdown or HTML document and gets a stable
link; the document shows up in their artifacts list, keeps numbered versions,
and its content can be read back.

## Sub-features

- `artifact-create-cli` publishes a Markdown file as version 1.
- `artifact-list` shows the new artifact in `/artifacts` and in `artifact list`.
- `artifact-content` reads the stored version back.
- `artifact-reader` opens the share link on the reader host.
- `artifact-pages` publishes independent page revisions, reads history and restores a trashed page.
- `artifact-collections` organizes independent artifacts without changing source access.
- `artifact-agent-content` explicitly delegates content editing while preserving ordinary read access and owner-only sharing.
- `artifact-settings` configures reader tools inline, preserves unsaved changes and keeps Final artifacts editable.
- `artifact-sharing` stages audience, people and group roles inline, preserves existing access when adding a recipient, and distinguishes saved access from proposed changes.

## How to get to it (user POV)

- `agnes artifact create --markdown <file> --title <title>` in a terminal.
- The `New` button on `/artifacts`.
- The `Pages` and `Artifact Collections` sections on `/artifacts/<id>` when
  the knowledge spaces feature is enabled.
- `cli artifact page --help`, `cli artifact collection --help` and
  `cli artifact agent-access --help` for the matching command groups.
- The share link `http://artifacts.localhost:9100/p/<id>` the CLI prints
  (`https://<artifacts host>/p/<id>` on a deployed instance).

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. Launch already enabled Artifacts (local object store, host
  `artifacts.localhost`); nothing else is needed.

- **Publish.** Write `# Verify probe` to `<evidence>/source.md`, then run
  `cli artifact create --markdown <evidence>/source.md --title "Verify probe"
  --no-design-system`. Exit `0`; stdout `id=<id> title='Verify probe'
  head_version=1` and the link `http://artifacts.localhost:9100/p/<id>`.
- **List, CLI.** `cli artifact list --json`. The array holds one object with
  `"title": "Verify probe"` and the same `id`.
- **List, browser.** Navigate to `http://127.0.0.1:9100/artifacts`. `find
  "Verify probe"` returns `link "Verify probe"`, `button "Watch Verify
  probe"`, `button "Actions for Verify probe"`; the card reads `Draft · You ·
  Private`.
- **Content.** `curl http://127.0.0.1:9100/api/artifacts/<id>/content`.
  `"title":"Verify probe"`, `"version":1`, `"representation":"author_markdown"`.
- **Reader.** Navigate to `http://artifacts.localhost:9100/p/<id>`. The page
  passes through the sign-in handoff (`/artifacts/handoff` on
  `127.0.0.1:9100`, then `/_handoff` on the reader host) and lands back on
  the clean URL; `get_page_text` reads `Verify probe`.
- **Reader comment.** Navigate to `…/p/<id>/review`, fill the textbox
  `Comment on the whole document`, click `Post document comment`. Read back
  with `curl http://127.0.0.1:9100/api/artifacts/<id>/comments`: one
  `"kind":"document"` entry with the text and a `url` on
  `http://artifacts.localhost:9100`.
- **Side effect.** `find <run dir>/state/artifacts -name source.md` lists
  `.../artifacts/<id>/v1/source.md`.

Knowledge spaces preconditions:

- **Sharing draft.** Enable `features.artifact_settings_redesign` in the isolated instance configuration. Open the artifact detail and its Sharing section. Add an existing test account, check that the selected audience stays unchanged, then choose Save sharing. Read back `GET /api/sharing/artifact/<id>` and `GET /api/artifacts/<id>` independently: the new direct role exists, other grants and the audience are unchanged. Stage another role or audience change, then Cancel: the saved summary remains the same and Save sharing is disabled. Check that copying a link during pending edits reports the saved audience. Explicitly switch the audience and verify both the form and a second read-only view after saving. Run the permission check as a non-owner: the sharing editor is unavailable and the sharing write endpoint refuses the mutation.

- Enable `features.artifact_knowledge_spaces` through the server-config UI
  or `POST /api/admin/server-config` with
  `{"sections":{"features":{"artifact_knowledge_spaces":true}}}`. Keep
  the feature off for the first refusal check.
- Use a real-auth disposable run for permissions. Create an owner, a Reader
  and a second person with no source grant using the persona helper. An Admin
  alone cannot prove independent visibility. Send each persona's authorization
  header from its header file; never include token contents in evidence.
- Keep the published artifact's original content and version as a control.
  Save request/status/readback evidence under `evidence/artifact-spaces/`.

- **Switch refusal, REST.** With the switch off, `GET
  /api/artifacts/<id>/pages` and `GET
  /api/artifacts/<id>/collection-members` answer `404` with
  `artifact_knowledge_spaces_disabled`; the matching MCP tools are hidden.
  Enable the switch and repeat the page read; it includes the homepage.
- **Independent page revisions, REST.** `POST
  /api/artifacts/<id>/pages` twice with
  `{"title":"Research","markdown":"# Research\nFirst finding"}` and
  `{"title":"Plan","markdown":"# Plan\nFirst plan"}`. Both answer `201`
  with distinct page IDs and version `1`. `POST
  /api/artifacts/<id>/pages/<page-id>/versions` with
  `{"markdown":"# Research\nUpdated finding","base_version":1}` updates
  only that page. Update the other page from its own version `1`; read both
  `/content` routes and the homepage `/content` to confirm their independence.
- **Stale page refusal, REST.** Repeat the first page's publish using
  `base_version: 1`; expect `409`. Read `/content` again: the accepted text is
  unchanged. `GET /api/artifacts/<id>/pages/<page-id>/versions` returns its
  published history. `DELETE /api/artifacts/<id>/pages/<page-id>` answers
  `204`; normal page get becomes unavailable. `POST` its `/restore` route
  answers `204`; read its content and history again.
- **Page editing, browser.** As the owner, open `/artifacts/<id>`, find
  `Pages`, choose `New page`, enter `Title` and `Markdown`, then choose
  `Publish page`. Reopen the new row and read its text. Choose `Edit page`,
  change text and publish; reopen to verify the new text and select an older
  row in `Page history` to verify retained text. Edit again, change text,
  choose `Cancel`, then `Discard changes`; reopen and confirm no revision
  was published. Move the page to trash through its row actions, restore it
  and reopen. Repeat reading as the Reader; editing controls are unavailable
  and direct writes are refused. Capture desktop, narrow-screen and dark-theme
  views as separate evidence.
- **Collection membership, REST.** Create another ordinary artifact as the
  homepage. `PUT /api/artifacts/<collection-id>/collection` with
  `{"enabled":true}` answers `204`. `PUT
  /api/artifacts/<collection-id>/collection-members/<source-id>` with `{}`
  answers `204`. Read the `/collection-members` list and the source's
  `/collections` list; each shows the other artifact. `DELETE` membership,
  then `GET /api/artifacts/<source-id>`: the source still exists with its
  original content and grants.
- **Collection access, REST and browser.** Share only the homepage with the
  second person. Its `/collection-members` read must not reveal the source's
  title, ID or content; `partial` signals unavailable membership. As the
  source owner, explicitly share the source with that person through the
  existing Share controls. Repeat their list/read to see the source; revoke
  that source grant and repeat to see it disappear. Browser checks: enable a
  homepage with `Use as a collection homepage`, find and add an artifact,
  open its link, then remove membership and verify the source still opens.
- **Explicit agent content access, CLI and REST.** As the human owner,
  `cli artifact agent-access grant <id> <agent-id>`, then `GET
  /api/artifacts/<id>/agent-content-grants`: the grant names that agent and
  owner. An agent with ordinary read access can now edit content; its
  sharing/settings writes remain refused. An agent without read access still
  cannot read or publish. A restricted agent's grant/revoke request is
  refused. `cli artifact agent-access revoke <id> <agent-id>` and list again;
  the grant is gone and subsequent content publishing is refused. Verify
  the MCP mirrors with the same owner and restricted credentials separately.

- With `features.artifact_settings_redesign` enabled, open an artifact and inspect **Overview**, **Connections** and **Settings**. Existing version, decision, comment, Page, Collection, data, webhook, private-label and watch controls retain their original API paths and permissions.
- In **Settings → Reader experience**, change the opening mode or one of the eight menu shortcuts. Switch to Overview and back: the unfinished edit remains. Save, reload, then read the artifact through CLI/REST to confirm the saved value. Turn the whole menu off and on and verify individual shortcuts are preserved. Cancel a later edit and verify the last saved values remain.
- Follow **Manage sharing** from Overview, switch away while its hash remains in the URL, and follow it again. Settings and Sharing must open. Check the nested access-request and transfer anchors, plus `#pd-tags` opening the private sidebar disclosure. Collapse and Expand all affect only the active view.
- In **Publication & review**, change Draft/Final through the phase field and Save publication settings. Check default/off/custom reminders and an admin-enforced lead time. Change validity, save, reload and read back. Final remains editable: publish an update and confirm Final stays set. A Reader cannot change the phase or open a working copy.
- Check desktop, 768 px and dark theme. The saved right column must show audience, permitted named recipients, owner, role, data context and published content/design systems. Unfinished settings never appear as saved context.
- A Final Collection can add members while retaining independent member access. The opt-in **Marked as final** webhook identifies the current published version. Keep custom receiver headers separate from HMAC verification; do not send a verification delivery to an unrelated receiver.

## Gotchas

- Page revisions, stale refusal, readback/history, trash/restore and collection
  add/remove without source deletion have been exercised through the real
  REST API. The browser and explicit-agent-grant steps above are acceptance
  instructions; running the REST sequence alone does not verify them.

- The Browser pane blocks every request a sandboxed document frame makes
  (`net::ERR_BLOCKED_BY_CLIENT` on `/_static/*.js` and on
  `/review/frame`, while `curl` of the same URL answers `200`): the top-level
  reader page, the handoff and the review side panel work there, but the
  rendered document body inside the review frame and the reader menu do not.
  Playwright loads them (verified on `/review`: the frame and every
  `/_static` asset answer `200`).
- `curl` of the share link answers `401` (no reader session), not the document.
- `find` straight after `navigate` can return no match while the list is
  still loading; wait a second and repeat.
- Without `server.public_url` the reader host answers `503
  artifacts_handoff_unconfigured`; launch sets it.
