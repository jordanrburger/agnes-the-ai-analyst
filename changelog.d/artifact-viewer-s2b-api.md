### Added
- **The artifact viewer can read live-data state from the main origin**
  (behind `artifact_viewer`). `GET /api/artifacts/{id}/data-status` answers,
  for the person in their own browser session, the freshness, refusals, held
  state, refresh permission and refresh progress of the version the viewer
  shows, as the reader host would answer that person's frame; query errors
  come back as a code and an approved sentence, never their text.
  `GET /api/artifacts/{id}/data-progress` reads the reader's own fetch run.
  A `view` code from `POST /api/artifacts/{id}/embed-codes` now comes with a
  frame ticket, so the viewer can ask whether its frame still has live data
  instead of guessing.
- **"Reading now" and the cursor choice in the artifact viewer** (behind
  `artifact_viewer` and `artifact_live_cursors`).
  `GET /api/artifacts/{id}/presence` lists who chose to be shown on a version
  or Page, audited `artifact.presence.read`, and
  `PUT /api/me/artifact-live-cursors` stores the reader's Show/Hide choice
  under their own browser session. A personal access token, an agent, a
  shared session and an admin's view-as get no presence and cannot make a
  person visible.
- **The viewer receives what the old reader's bar used**: `include=viewer`
  carries the instance's status-bar settings (`status_bars.draft_mode`,
  `status_bars.expiry_warning_days`, read on every request), `/spaces` items
  carry `navigation_enabled`, and the comment list carries `page_passages`.

### Changed
- **The artifact viewer offers a chat only where the reader host does**:
  `may_start_chat` and `ask_url` also require that the caller is not an
  admin's view-as and that the artifact has a share id the chat can open it by.
- **Role-split deployments send the viewer's presence routes to the gateway
  process** (`/api/artifacts/*/presence`, `/api/me/artifact-live-cursors` in
  the main-origin `@gateway` matcher of `Caddyfile` and
  `deploy/caddy/Caddyfile.mtier`), where the live-cursor rooms live.
