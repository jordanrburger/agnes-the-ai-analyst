### Fixed
- **The artifact viewer opens readers on the version they are meant to see.**
  With `artifact_reader_version` on, `GET /api/artifacts/{id}` gives Readers
  and Commenters the reader version (its number, summary, summary-edit hint,
  systems and checkable-numbers flag), as every other reader surface already
  did, and the detail page's summary-edit offer and systems follow the same
  version; Editors, the owner and admins keep the current version.
- **An agent, shared session or data-app viewer no longer sees its person's
  private state in the viewer.** The last read, private tags, the summary
  authorship hint and the Editor's list of personal agents are given only to
  the person themselves.
- **An admin's agent or narrowed token no longer counts as admin in the
  artifact viewer and its settings sheet**, and a paused admin follows the
  `admin_pause_covers_reads` switch as on the detail page.
- **The viewer's sharing mark and the settings reach card ignore access that
  has ended**: an ended group, Everyone, person or public link no longer makes
  an artifact look shared.
- **The viewer can mint a reading code for a Page** (`purpose: "view"` with
  `page_id` on `POST /api/artifacts/{id}/embed-codes`), under the same switch
  and access rules as the home Page.
