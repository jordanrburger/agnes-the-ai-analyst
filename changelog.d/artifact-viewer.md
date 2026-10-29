### Added
- **A full-page artifact viewer, behind the `artifact_viewer` switch (off by default, #5318).** With it
  on, opening an artifact lands on a viewer: a slim bar with Back, the title, status, Live data, a version
  picker that shows an older version in place, Ask Agnes, Present (full screen, Esc to leave), Share and ⋯
  (open, copy links, Watch, Settings, rename, link and password, trash, restore, purge), the artifact on
  the whole canvas, one notice area for what changed since your last visit, an older version, access
  requests and the trash, one panel button that opens Comments, Versions (with Compare), Decisions and
  Details, and a settings sheet where each change applies as soon as it is made.
  Clicking an artifact (not an app) on Artifacts opens it in Agnes instead of a new tab. Share opens one
  dialog for groups and their roles, people with their own access, who can open the link, the link to copy
  and who opened it recently; apps show their link in it too. Artifacts adds Quick look (Space or the
  expand button; ← and → step through the list), and watching asks one question, "Tell me when this
  changes?", with the channel, agent, URL and timing under More options. A preview whose version content
  can't be read shows the cover and an Open button. With the switch off, the artifact page and the
  Artifacts list behave as before. Readers see the shortcuts the author left on under For readers
  (Present, Versions, Comments, Ask Agnes, copy links); editors always see all of them, and
  presentation turned off hides Present for everyone. The versions list (`GET /api/artifacts/{id}/versions`, CLI, MCP)
  now names each version's author in `author_name`, and `embed-codes` takes `purpose: "view"` for the
  viewer's frame, which carries live data and counts as a read.
  Where the web editor is also on (`artifact_web_editor`), an Editor gets a pencil in the bar: **Edit** opens the
  web editor, **Edit with Agnes** opens editing with Agnes for a page the editor can't keep, and on a Final artifact
  it opens Settings to reopen it as a draft. Links with `?edit=1` (the list's Edit, the document menu) open the
  editor directly in the viewer too, and a public tag in Details opens Artifacts filtered by it, like the classic
  page. `GET /api/artifacts/{id}?include=viewer` adds `viewer.edit` (`state`, `route`, `reason`, `agnes_url`,
  `draft_saved_at`). When you have unpublished changes in the editor, the viewer says so in a note and Edit becomes
  **Continue editing**. The web editor's bar is now the same bar as the viewer's (Back, the title, the save state,
  Document/Slides, Page settings, Preview, Publish, ⋯ and a "Comments" button with the open count); Back and
  Discard return to the artifact instead of the Artifacts list, and its comments use the viewer's comment cards,
  replies included.
  In the viewer, comments are a "Comments" button with the open count. Each comment shows who wrote it, the
  passage it is about and the comment itself, with Reply and Resolve on the card. Selecting text in the page
  starts a comment on that passage; commented passages are highlighted, clicking one opens its comment and
  clicking a comment's quote scrolls the page to it. Final artifacts show Final in the bar. Settings has a section
  index (General, Comments, Reader view, Live data, Activity, Automations, Ownership) and shows one section at
  a time; the reader menu's items sit behind Customize. The "Unpublished in the editor" band on Artifacts is
  one line until you show its list.
  Sharing an artifact uses one field for people and groups, one "Who has access" list, and "General access" as
  one choice; changes still save together with Save, so a group share that needs approval is one request.
  Selecting text in the viewer shows a "Comment" button next to the selection instead of opening the panel; a
  comment's highlight stays on later versions while its passage is still there; highlights have dark-mode
  colours. The ⋯ menu groups the extra copy links under "Copy another link" and the link and password actions
  under "Link and password". The version picker shows from the second version on, as "Version N".
