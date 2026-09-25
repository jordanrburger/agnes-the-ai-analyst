# Artifacts: sharing with people, status bars, presentation mode

Issue: #2815, items 7, 8, 14 and 15. Builds on the Artifacts feature
([`docs/artifacts.md`](../../artifacts.md),
[`2026-09-15-publications-design.md`](2026-09-15-publications-design.md)).

## Goals

1. **Share with people (14).** An owner can give an individual Agnes user the
   Reader, Commenter or Editor role on an artifact, next to groups, and the user is told.
2. **Status bars (7 + 8).** The reader host shows Agnes-owned bars at the top of
   the document. A draft bar names the owner. A validity bar is shown for a final artifact with an
   expiry date. A "data held" bar explains why per-reader live data is missing.
3. **Presentation mode (15).** A reader can present any artifact as slides:
   full screen, keyboard paging, slide counter, thumbnails, deep link.

## Non-goals

- Per-user grants for any resource other than artifacts. The generic
  `resource_grants` RBAC layer is unchanged.
- Guest accounts. Outsiders keep the (password-protected) public link.
- Tamper-proof chrome. The bars and the presenter are appended to the author
  document the way the reader menu already is (`_menu_tail`), so a determined
  author script can hide them. The bars only explain; data stays held
  server-side regardless. The trusted shell with a sandboxed iframe is issue item 9, which is separate.
- PDF/PPTX export, speaker notes, expiry reminders before the date, automatic
  state change at expiry.

## Decisions (agreed 2026-09-25)

| Question | Decision |
|---|---|
| Scope of per-user grants | Artifacts only |
| Finding a person | Type-ahead on name and email, any signed-in user may search |
| Draft bar | Shown on every `draft` artifact, names the owner, cannot be dismissed |
| Expiry | Only a `final` artifact may carry `expires_at`; reopening to draft clears it |
| At expiry | Content stays readable; the bar turns red: "Expired on …, the content may be out of date" |
| How forced | Appended script, same mechanism as the reader menu |
| Slide boundaries | Explicit marks, then `<hr>`, then top-level headings |

## 1. Sharing with people

### Data

New Postgres-only table `artifact_user_grants`, created by Alembic migration
`0167_artifact_user_grants` (down_revision `0166_merge_upload_graphrename`).
Following A3, there is no DuckDB step.

| Column | Type | Notes |
|---|---|---|
| `artifact_id` | FK `artifacts.id` ON DELETE CASCADE | PK part |
| `user_id` | FK `users.id` ON DELETE CASCADE | PK part |
| `level` | `read` / `contribute` / `manage` | CHECK constraint |
| `assigned_by` | user id | |
| `assigned_at` | timestamptz | |

All three levels live in the one table. A user grant needs no
`resource_grants` row. The group side stays split, as today: read in
`resource_grants`, contribute/manage in `artifact_grants`.

Repository methods on `ArtifactsPgRepository`: `user_grants_for(artifact_id)`,
`set_user_grant(...)`, `remove_user_grant(...)`, `user_level(artifact_id, user_id)`.

### Access

`app/artifacts/access.py::effective_level` gains a user-grant branch after the
owner check. The result is the strongest of the user grant, the group grants and
the read grant. `effective_level` is the single resolver, so every caller that
goes through it picks the change up without edits. Those callers are
`require_artifact_level`, `reader_auth.reader_level`, comments, watches and the
service actor level. Two places bypass it with their own SQL and must add the
user grant explicitly:

- `artifacts_pg.py::list_view`. The `reachable` clause and the `_EDITS` clause
  cover direct grants. The row carries `shared_directly: bool` next to
  `via_group_ids`, so *Shared with me* shows "Shared with you directly".
- `app/web/router.py::_artifact_shared_with`, which lists the people as well as the groups.

### Live-data audience

`src/artifacts/audience.py` gains `uncovered_users(artifact, account)`. It follows the
`owner_covered` rule: a user grantee is covered when the account's allowed
audience includes Everyone, or intersects the user's groups, or the user is an
admin. `audience_covers` fails when any user grantee is uncovered. The 409
`audience_exceeded` body names the uncovered people as well as the uncovered groups.
`ArtifactService.share_user_ids` sits next to `share_group_ids`.

### API

`PUT /api/sharing/artifact/{id}` (`app/api/sharing.py`) accepts an optional
`users: list[{email, level}]`. The list is the desired end state for direct grants. When it is
omitted, direct grants are untouched, so existing callers keep working.
- An email that does not resolve to an active human user answers `422 unknown_user`
  and names the email.
- Service accounts are refused.
- Sharing with the owner is a no-op.

Validation, the audience guard and the `share_generation` bump run in the same
`_artifact_reach_lock` block as groups. The audit action `artifact.share.update`
params gain `user_ids` and `removed_user_ids`. The `GET` response gains
`users: [{user_id, email, name, level}]`.

New `GET /api/sharing/people?q=&limit=`:
- Open to any signed-in user.
- `q` has at least 2 characters; `limit` defaults to 10 and is capped at 10.
- Matches name or email case-insensitively and returns `{user_id, email, name}`.
- Leaves out service accounts, deactivated users and the caller.
- Audit posture: a read with an exempt reason (a directory lookup that returns no artifact content).
- Rate-limited per user, following the existing per-user limiter pattern.

Built on `users_pg.search_recent` or a sibling method.

### Notification

When a PUT adds a user or raises their level, the new grantee gets:
- an in-app notification through `publish_notification`, carrying the artifact title, the
  sharer's name, the role and the reader link;
- an email through `send_smtp_email` when SMTP is configured, with plain-text and
  HTML bodies, the same content, no document content and no data.

Removal or a lowered level sends nothing. A notification failure never fails the
share. It is logged and the share still commits.

### Surfaces

- **Web.** The *People & access* panel (`artifact_detail.html`, `artifacts.js`)
  adds an "Add person" type-ahead against `/api/sharing/people` and lists people
  with a role select and a remove button, next to groups.
- **CLI.** `agnes artifact share <id> --user <email> [--level …] [--remove]` is
  repeatable, next to `--group`.
- **MCP.** `artifact_share` / `artifact_unshare` accept `users` (emails), and
  `artifact_share_get` returns them.
- `docs/artifacts.md`: the permission table and the sharing section.

## 2. Status bars

### Data

The same migration `0167` adds `artifacts.expires_at timestamptz NULL`.
- The service refuses to set it unless `status = 'final'` (`422
  expiry_requires_final`).
- A transition to `draft` clears it.
- A past date is allowed; it just shows as expired.

`expires_at` is exposed wherever status is: settings API, `GET` artifact, `/p/{s}/meta`,
CLI `agnes artifact set --expires YYYY-MM-DD|none`, MCP settings tool, and the detail
page next to the status control.

### Rendering

One new reader-host script, `app/web/static/artifacts/status-bar.js`, is added
to `_STATIC_FILES` and appended by `_tail` whenever at least one bar applies.
- It follows the reader-menu pattern: inputs come as `data-*` attributes, the DOM is built with
  `createElement`/`textContent`, CSS is an inline `<style>` byte-identical to
  `status-bar.css`, which a test pins.
- The bar is a fixed stack at the top. The script adds matching `padding-top` to `body`, so no content hides
  under it.
- The z-index is just below the reader menu's.

| Bar | When | Copy (English; the UI copy stays English like the rest of the reader host) | Action |
|---|---|---|---|
| Draft | `status='draft'` | "Draft · by {owner name}" | Editors and above: "Mark as final" links to the detail page |
| Valid until | `final` and `expires_at` in the future | "Valid until {date}" (muted) | none |
| Expired | `final` and `expires_at` in the past | "Expired on {date} · the content may be out of date" (danger) | none |
| Data held | `data_mode='viewer'` and `viewer_hold()` returns a hold for the rendered version | why ("This document shows data under your own identity, so every version is checked first."), state from `HOLDS`/`AUTHOR_HOLD`, contacts | "Contact the author" (mailto owner) and, when `instance.support` is set, "Agnes support" (main-host home, where the Support panel lives) |

- The bars cannot be dismissed. The date is formatted in the reader's locale in the browser from an
  ISO value.
- The server decides which bars apply. The script only renders them, so a
  stale client never invents a bar.
- The held state comes from the existing `viewer_hold()`. A version still under
  review shows "Checking this version…". The bar does not poll; the live-data
  manifest already reports `held`.
- `/raw`, `?raw=1`, `/review/frame` and `/v/{n}` carry the same bars, except the
  raw forms, which stay byte-exact.

## 3. Presentation mode

### Entry

- A **Present** item in the reader menu (`reader-menu.js`).
- A URL fragment `#present` or `#present=N`, where N is the 1-based slide. The fragment
  never reaches the server and needs no route. Leaving the presentation clears it;
  paging updates it with `history.replaceState`, so a copied link opens on that slide.

### Script

`app/web/static/artifacts/present.js`, appended by `_tail` on every non-raw
document response, is small and idle until entered. It uses the same inline-CSS pattern
(`present.css`, pinned by a test).

**Slide detection**, the first rule that yields at least 2 slides wins:
1. Elements carrying `data-slide` or class `slide`: each is one slide.
2. `<hr>` elements at the top level of the content root: they split it into runs.
   Markdown `---` already renders as `<hr>`.
3. Top-level headings. The highest level that occurs more than once opens a new slide.
   Content before the first heading is slide 1.
4. Otherwise the whole document is one slide, and Present still works.

The content root is `main` or `article` when there is exactly one of them, else `body`,
ignoring Agnes-injected nodes.

**In place, not copied.** Entering tags each top-level node of the content root
with its slide index and sets a class on `<html>`. CSS then hides every node not
in the current slide and fits the current one to the viewport by scaling it down
only when it overflows. Nodes are never cloned or moved, so live charts,
`agnes-artifact.js` bindings and author scripts keep working. Leaving removes
the class and restores the scroll position.

**Controls:**
- Right, Space and PageDown go forward; Left and PageUp go back. Home/End jump to the first and last slide.
- Esc leaves full screen first, then the presentation.
- A slide counter, previous and next buttons, and a toggleable thumbnail strip, built from
  slide titles (the first heading, else "Slide N"), not rendered images.
- Full screen uses the Fullscreen API when the document may call it. `PERMISSIONS_POLICY` already
  allows `fullscreen=(self)`; whether the opaque-origin sandbox permits it is
  verified in the browser during the build. When it is refused, presentation still fills the window.
- The behaviour mirrors the chat deck preview (#2919), but no code is shared. That island
  renders PNGs on the main origin and cannot run on the reader host.

In presentation mode the status bars collapse to a small corner badge ("Draft",
"Expired", "Data held"). Tapping it shows the full text.

### Authoring guidance

- `docs/artifacts.md` gains a *Presenting* section covering the detection rules and
  `<section class="slide">`.
- The artifact-publisher skill/agent instructions shipped in this repo gain one paragraph:
  when asked for a presentation, mark slides explicitly.

## Testing

- **Migration and repo:** `artifact_user_grants` CRUD and `expires_at` round-trip on PG
  (`tests/db_pg/`).
- **Access:** a direct grant yields the level on every resolver path. It covers the list
  `reachable`/`_EDITS` and `shared_directly`. The strongest of user, group and read wins. A removed grant
  revokes access. Owner, admin and agent-principal behaviour is unchanged.
- **Sharing API:**
  - users end-state semantics; omitted `users` leaves grants untouched;
  - `unknown_user`, service account refused;
  - `audience_exceeded` names an uncovered user;
  - `share_generation` bumped; audit params.
- **People search:** min length, cap, exclusions, non-admin allowed, anonymous refused.
- **Notification:** in-app payload plus email on add or raise, none on removal or lowering; an SMTP failure does not
  fail the PUT.
- **Expiry:** refused on draft, cleared on reopen, exposed on meta/API/CLI/MCP.
- **Reader:**
  - which bars' data attributes appear for each state combination;
  - raw forms stay byte-exact;
  - CSS byte-identity pins for both scripts;
  - `_STATIC_FILES` entries.
- **Presenter:** slide detection lives in a DOM-free function (it takes a list of
  `{tag, level, isSlide}` descriptors and returns slide ranges), exported on a
  global like `session_transcript_model.js`. It is exercised through node from pytest the way
  `tests/_transcript_js.py` does, with one fixture per rule. The Fullscreen/sandbox behaviour is verified by hand in the
  browser and recorded in the PR.
- **Parity guards:** MCP tool parity, audit catalog and route posture, CLI coverage.

## Rollout

- Everything is behind the existing artifacts feature switch. There is no new flag.
- Postgres-only, like the rest of Artifacts.
- One `changelog.d/` fragment.
