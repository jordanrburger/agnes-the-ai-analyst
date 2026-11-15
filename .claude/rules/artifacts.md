---
paths: ["src/artifacts/**", "app/artifacts/**", "app/api/artifacts*.py", "app/api/artifact_*.py", "app/web/**/*artifact*", "web/src/**/*artifact*", "cli/commands/*artifact*.py", "src/repositories/*artifact*", "src/models/artifacts.py"]
---

# Artifacts

The reader host serves author-written HTML and JavaScript for every author on
the instance, so these rules hold the boundary between author code, readers'
data and the main origin. ART numbers match `docs/artifacts.md` → *Invariants*.

1. Change data mode, data identity or any other live-data setting only through
   `ArtifactsService.set_data_settings` (or `ArtifactsService.create` with
   `data_settings`, which runs the same gate), because that is where `viewer` mode
   requires an approved author and `shared` an audience-covering account. A new
   MCP tool, CLI command, clone or bulk endpoint calls the service, never the
   repository (ART-1). Check: `tests/test_artifacts_invariants.py`.
2. Create versions only through `ArtifactsService._write_version`, with the
   publishing actor as author (an agent publishes as its human owner). A clone,
   import or hand-over is authored by the target owner, who must be an approved
   author, and the copy needs a fresh security review before viewer data
   reaches it (ART-2): the copy is a new version, so it starts with no
   `code_review_state` of its own; never copy the source version's review
   state or findings onto it. Check: `tests/test_artifacts_invariants.py` guards the
   write path; which actor you pass is review.
3. Decide viewer data with `version_author_approved`
   (`src/artifacts/viewer_authors.py`) on every read, failing closed, so
   removing someone from `Artifact live-data authors` holds their data at once
   (ART-3). Check: `tests/test_artifacts_data_routes.py`,
   `tests/db_pg/test_artifacts_data_reader_pg.py`.
4. Serve author content only sandboxed (opaque origin, no `allow-same-origin`,
   no `allow-forms`) with `connect-src` naming at most the artifact's own
   reader host; start from `CONTENT_CSP` in `app/artifacts/headers.py`, because
   author code must reach no other network (ART-4). Two exceptions, both
   behind `artifact_embeds`: `frame-src` for two Google Sheets and Docs paths on
   a page with no live data or form responses (`google_frames_allowed`, never
   on an inert preview), and external playback outside the sandbox through
   `GET /_embed/play`, started by a trusted parent. Check:
   `tests/test_artifacts_headers.py`, `tests/test_artifacts_embed_codes.py`,
   `tests/test_artifacts_embeds_reader.py`.
5. Give author code no write path: a comment or form response is saved by a
   reader-host page under the reader's own session and CSRF token, never by the
   document. The one exception is `POST /p/{share}/engagement`, where a document
   reports the numbers of its own load on a purpose-only token; it carries no
   content, reaches no other row, reads no cookie and does not touch
   `origin_allowed`. The token holds no reader identity: a signed-in reader's
   name lives on the server-side visit row, and a named report is re-checked
   against that row and never inserts. Live cursors (switch
   `artifact_live_cursors`) add two writes on a purpose-only presence token bound
   to one reader and one room: the reader's ephemeral cursor (memory only,
   dropped unless the reader chose to be shown) and setting that reader's choice
   to `hidden`. The token never makes a reader visible (`403 consent_required`)
   and reaches no other person or room; only the trusted page
   `/p/{share}/presence/choice`, under the reader-host session and CSRF token,
   or the artifact viewer's `PUT /api/me/artifact-live-cursors`, under the
   person's own main-origin browser session and CSRF check, does. Keep the reader host out of `CORS_ORIGINS` and
   `AGNES_CSRF_ORIGIN_ENFORCE` on, since either reopens the main origin. Check:
   `tests/test_artifacts_reader_host_cannot_csrf_main_origin.py`,
   `tests/test_artifacts_engagement.py`, `tests/test_artifacts_presence.py`,
   `tests/db_pg/test_artifact_viewer_state_pg.py`.

Full detail: `docs/artifacts.md` → *Invariants* and *Security model*.
