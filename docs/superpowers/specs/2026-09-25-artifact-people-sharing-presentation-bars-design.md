# Artifacts: sharing with people, status bars, presentation mode

Issue: #2815, items 7, 8, 14 and 15. Builds on the Artifacts feature
([`docs/artifacts.md`](../../artifacts.md),
[`2026-09-15-publications-design.md`](2026-09-15-publications-design.md)).
An independent review of the first draft (GPT gpt-6-astra, 2026-09-25) is
folded in. Its findings are the reason for the atomicity, prospective-audience,
route-matrix and DOM-model sections below.

## Goals

1. **Share with people (14).** An owner can give an individual Agnes user the
   Reader, Commenter or Editor role on an artifact, next to groups. The user is told
   through the channels they already have.
2. **Status bars (7 + 8).** The reader host shows Agnes-owned bars at the top of
   the document:
   - a draft bar that names the owner;
   - a validity bar for a final artifact with an expiry date;
   - a "data held" bar that explains why per-reader live data is missing.
3. **Presentation mode (15).** A reader can present any artifact as slides:
   full screen, keyboard paging, slide counter, slide list, deep link.

## Non-goals

- Per-user grants for any resource other than artifacts. The generic
  `resource_grants` RBAC layer is unchanged, and so is agent / restricted-principal
  authority (see §1 Access).
- Guest accounts. Outsiders keep the (password-protected) public link.
- An in-app notification inbox. `app/notifications.py` fans out only to desktop
  WebSockets that nothing in the repo can authenticate today
  (`app/api/notifications_ws.py`, issue #412), so it is not a delivery channel.
- Tamper-proof chrome. The bars and the presenter are appended to the author
  document the way the reader menu already is. A determined author script can hide
  them. The bars only explain; held data stays held server-side. The trusted
  shell is issue item 9.
- PDF/PPTX export, speaker notes, expiry reminders, automatic state change at expiry.

## Decisions (agreed 2026-09-25)

| Question | Decision |
|---|---|
| Scope of per-user grants | Artifacts only |
| Finding a person | Type-ahead on name and email; any signed-in user may search |
| Telling the person | Email when SMTP is configured, plus Telegram or Slack when the user has linked them (Telegram preferred when both are linked, so one message, not two); a "New" badge in *Shared with me* until first open |
| Draft bar | Shown on every `draft` artifact, names the owner, cannot be dismissed |
| Expiry | Only a `final` artifact may carry `expires_at`; every transition away from `final` clears it |
| At expiry | Content stays readable; the bar turns red: "Expired on …, the content may be out of date" |
| How forced | Appended script, same mechanism as the reader menu |
| Slide boundaries | Explicit marks, then `<hr>`, then top-level headings; one slide when the structure is unsafe to split |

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
| `assigned_at` | timestamptz | when the grant was made |
| `seen_at` | timestamptz, nullable | set when the grantee opens the reader route; drives the "New" badge (not `artifact_reads`, which stays opt-in) |

All three levels live in the one table; a user grant needs no `resource_grants` row.
The migration is registered in:
- `src/models/artifacts.py`: the model;
- `src/models/__init__.py`: the export;
- `src/db_pg.py` metadata, as usual.

Downgrade drops the table and the `expires_at` column (§2).

Repository methods on `ArtifactsPgRepository` take a connection, so the sharing
write can run in one transaction:
- `user_grants_for(artifact_id)`;
- `replace_user_grants(conn, artifact_id, grants, actor)`, which returns the diff:
  added, raised, lowered and removed;
- `user_level(artifact_id, user_id)`.

### Access

`app/artifacts/access.py::effective_level` gains a user-grant branch after the
owner check. The result is the strongest of the user grant, the group grants and
the read grant. Callers that already go through it pick the change up:
- `require_artifact_level`;
- `reader_auth.reader_level`;
- the comments API;
- the watches API, `watcher_level` and `_subscriber_level`;
- the service actor level.

Every place that derives sharing state on its own is updated explicitly:

| Place | Change |
|---|---|
| `artifacts_pg.py::list_view` (`reachable`, `_EDITS`, open counts) | include direct grants; project `shared_directly` and `new_for_me` (a direct grant whose own `seen_at` is still null) |
| `app/web/router.py` list grouping (~:15078–15107) | a "Shared with you directly" bucket instead of falling through to Everyone; a "New" badge |
| `app/services/library_sharing.py` visibility, as used by `app/api/sharing.py` GET/PUT responses and the list badge | artifact-aware: an artifact with direct grants only is "shared", never "private" |
| `app/web/router.py::_artifact_shared_with` | list people as well as groups |
| `app/artifacts/reach_summary.py` | separate people and group inputs; uncovered-user results |

**Principals stay unchanged, deliberately.** `src/grant_intersection.py` and
`app/auth/access.py` derive agent and restricted-principal authority from group
grants. A direct human grant must not become agent or shared-session authority.
Tests prove that.

### Live-data audience

`src/artifacts/audience.py`: `audience_covers`, `audience_ok` and the sharing
guard gain an optional `user_ids` argument.
- `None` means the current direct grants.
- `[]` means none.
- A list is the prospective set.

A user is covered when the account's allowed audience includes Everyone,
intersects the user's groups, or the user is an admin (the `owner_covered` rule).
The sharing PUT validates the complete resulting audience (retained plus new groups
and people) before any write. So adding an uncovered person is refused with
`409 audience_exceeded`, and the body names the people as well as the groups. A
pure removal — the prospective `users` is a subset of the stored grants and
`group_ids` is untouched — is exempt from the guard entirely: it can only shrink
access, so it is always allowed even if it leaves someone else uncovered (that
state may already exist and this call never widens it). `ArtifactService.share_user_ids`
sits next to `share_group_ids`.

### API

`PUT /api/sharing/artifact/{id}` (`app/api/sharing.py`):

- **Request.** `users: list[{email, level}] | None` is the desired end state for
  direct grants. For artifacts, `group_ids` becomes `list[str] | None`:
  - omitted (`None`) leaves group sharing untouched;
  - `[]` still means "no groups", so a people-only request cannot silently
    revoke groups.

  Non-artifact resource types keep today's semantics.
- **Validation.**
  - An email that does not resolve to an active human user answers `422 unknown_user`
    and names the email.
  - Service accounts are refused.
  - The owner in the list is a no-op.
- **Atomicity.** Ownership is authorised inside `_artifact_reach_lock`, not
  before it. All of the following run in one database transaction and commit or
  roll back together:
  - the group read grants (`set_shares` gains a connection-taking variant);
  - the group levels;
  - the direct grants;
  - the `share_generation` bump.

  Notifications are computed from the committed diff and sent after commit.
- **Audit.** `artifact.share.update` params gain `user_ids` and `removed_user_ids`.
- **Response.** `GET` and `PUT` responses gain `users: [{user_id, email, name, level}]`,
  declared on the response model so it is not dropped (`app/api/artifacts_models.py`).

**Ownership transfer** (`app/api/artifacts_admin.py`) takes the same reach lock,
bumps `share_generation` and re-validates the live-data audience for the new
owner. Grants survive a transfer. A grant held by the new owner is removed, because
ownership supersedes it.

**People search.** New `GET /api/artifacts/people?q=&limit=`:
- Lives on the artifacts router, so it is behind the artifacts feature gate. It is open to
  any signed-in user.
- A dedicated repository query, not `search_recent`:
  - `q` is trimmed and 2–64 characters;
  - `%`, `_` and the escape character are escaped (literal substring match on name or email);
  - active human users only, excluding the caller;
  - filtered before `LIMIT` (default 10, cap 10);
  - projects only `{user_id, email, name}`.
- Rate limit: 30 requests per minute per user, through the existing per-user
  limiter.
- Classification:
  - audit posture: exempt read (directory lookup, no artifact content);
  - MCP/CLI coverage: `_EXEMPT` as a UI-only helper, since CLI and MCP take emails directly.

### Telling the person

When a committed PUT adds a user or raises their level, a post-commit
step re-checks that the recipient is still active and still holds the grant, then sends:

- **Email**, when SMTP is configured, through `send_smtp_email`.
- **Telegram or Slack**, when the user has linked them, through the existing
  `watch_delivery.send_telegram` / `send_slack` helpers — Telegram takes
  priority when both are linked, mirroring watch delivery's single-channel
  pattern, so a dual-linked person gets one message, not two.

Content:
- It carries the artifact title, the sharer's name, the role and the reader link built
  from `reader_urls`.
- Every untrusted value (title, display names) is HTML-escaped in the email
  body and sent as plain text elsewhere.
- Never included: passwords, data tokens, query data, review findings or document content.

Removal or lowering sends nothing. A failed send is logged and never fails the share.

The "New" badge in *Shared with me* needs no sending at all. It clears the
first time the grantee opens the reader route (`seen_at` on their own
`artifact_user_grants` row) — regardless of whether they opt in to being
counted as a reader, so it stays decoupled from opt-in readership tracking.

### Surfaces

- **Web.** The *People & access* panel (`artifact_detail.html`, `artifacts.js`):
  - an "Add person" type-ahead;
  - people listed with a role select and remove, next to groups, visible
    only to the owner/Admin — unlike the group list, which every viewer
    sees read-only, naming an individual is a step further than naming a
    group;
  - the PUT sends only the side that changed.
- **CLI.** `agnes artifact share <id> --user <email> [--level …]` and
  `--remove-user <email>`, both repeatable. The existing `--group` and
  `--remove <group>` are unchanged.
- **MCP.** `artifact_share` / `artifact_unshare` accept `users` (emails), and
  `artifact_share_get` returns them.
- **Docs.** `docs/artifacts.md`: the permission table and the sharing section.

## 2. Status bars

### Data

Migration `0167` also adds `artifacts.expires_at timestamptz NULL`.

**Rules**, enforced in `ArtifactService`, which validates the resulting
`(status, expires_at)` pair under a row lock:
- `expires_at` may be non-null only when the resulting status is `final`. Otherwise
  the answer is `422 expiry_requires_final`.
- A request that sets `status=final` and `expires_at` together is valid.
- Every transition away from `final` clears it: reopen to draft, trash, and
  restore, which writes `draft` through the repository at `service.py:~1022`.
- A past value is allowed and simply shows as expired.
- A date-only input (`YYYY-MM-DD`) means the end of that day in UTC (the next day
  00:00:00Z, exclusive). The artifact is expired once the current time reaches that
  instant.

**Clearing.** `expires_at` is the one settings field where an explicit JSON `null`
means "clear". `app/api/artifacts.py`'s null-stripping is special-cased for it,
so omitted and null are distinct. Other fields keep today's behaviour.

**Surfaces:**
- settings API, `GET` artifact and `/p/{s}/meta`;
- CLI `agnes artifact settings <id> --expires YYYY-MM-DD|none`;
- MCP settings tool, where `expires_at` is the string `"none"` to clear
  (the tool-call framework cannot tell an omitted argument from JSON
  `null`, so it mirrors the CLI/API `--expires none` convention instead);
- detail page, next to the status control;
- the repository's selected columns and response models are updated.

### Route and injection matrix

| Route | Status bars | Presenter | Notes |
|---|---|---|---|
| `/p/{s}` (head) | yes | yes | via `_tail` |
| `/v/{n}` | yes | yes | via `_tail`; `?raw=1` on this route stays byte-exact, with nothing appended |
| `/raw` | no | no | byte-exact |
| `/review/frame` | yes | no | appended next to the existing review helper; still no live-data token |
| version embeds / visual diff | no | no | unchanged |

### Rendering

`app/web/static/artifacts/status-bar.js` is added to `_STATIC_FILES` and is
appended on every row marked "yes" above, even when no bar applies yet. It then
stays inert, and it can show a bar when state changes on an open page.

It follows the reader-menu pattern:
- The inputs are `data-*` attributes, escaped server-side like the existing tags
  (`pages.py:~701`).
- The DOM is built with `createElement`/`textContent`.
- The CSS is an inline `<style>` byte-identical to `status-bar.css`, which a test pins.

Layout:
- a fixed stack at the top, with matching `body` `padding-top`;
- a z-index below the reader menu;
- no dismiss control.

| Bar | When | Copy (English, like the rest of the reader host) | Action |
|---|---|---|---|
| Draft | `status='draft'` | Default (`artifacts.status_bars.draft: badge`): a small persistent "Draft" badge (reserved space, top-left of the stack), expanded on click/Enter/Space to "Draft · by {owner name}". `draft: full`: the bar is always expanded. | Editors and above (either mode): "Mark as final" links to the detail page |
| Expires soon | `final`, `expires_at` within `artifacts.status_bars.expiry_warning_days` (default 14 calendar days, UTC) of its last valid day, not yet reached | "Expires on {date}" (muted), or "Expires today" on the last valid day | none |
| Expired | `final`, `expires_at` reached | "Expired on {date} · the content may be out of date" (danger) | none |
| Data held | `data_mode='viewer'` and `viewer_hold()` holds the rendered version | why ("This document shows data under your own identity, so every version is checked first."), state from `HOLDS`/`AUTHOR_HOLD`, contacts | "Contact the author" (mailto owner) and, when `instance.support` is set, "Agnes support" (main-host home, where the Support panel lives) |

A `final` artifact with an expiry OUTSIDE the warning window (or none at all)
shows no bar for it — the date instead lives in the reader menu's About row
("Valid until {date}"), the one place it is shown unconditionally, so a
reader can always find it, not only in the last N days. Both
`expiry_warning_days` (non-negative int; `0` disables the pre-expiry warning
only, the Expired bar still shows) and `draft` (`badge` | `full`) are
`artifacts.status_bars.*` — editable in `/admin/server-config`, read per
request (no restart).

**Staying correct on an open page:**
- **Expiry.** The script schedules the switch between "no bar" / "Expires on
  {date}" / "Expired on {date}" at the window boundary and at the deadline, so
  it happens without a reload, and recomputes again on `visibilitychange` when
  a backgrounded tab becomes visible. Dates are always read in UTC.
- **Held data.** When `agnes-artifact.js` is present, the script subscribes to its
  `onData` updates. The bar appears, changes or disappears as the manifest's `held`
  changes, for example pending → approved or approved → held. It handles the helper
  loading after it.

  Without live-data updates, the state is the one at page load. A reload is the refresh,
  which is acceptable for a bar that only explains.

**Accessibility and print.** Initial statuses render as ordinary text; a
LATER change (an expiry window crossed, a held state that changed) is
announced through a polite `aria-live` region, without moving focus, and
only once per distinct new state. A hidden `@media print` line carries a
plain-text summary (draft/expiry/data held) so it still prints even when
the on-screen version is collapsed to a badge; interactive controls
(the corner badge, the draft toggle, mailto/support links) print as
nothing.

## 3. Presentation mode

### Entry

- A **Present** item in the reader menu (`reader-menu.js`).
- The fragment `#present` or `#present=N`, where N is the 1-based slide. It never
  reaches the server.
- Paging updates the fragment with `history.replaceState`. Leaving clears it.
- Entering from the fragment fills the window. Full screen needs a user gesture
  (Fullscreen API), so a fragment entry shows a "Full screen" button instead of
  requesting it.
- A per-artifact **`presentation`** setting (fix round 2): `off` | `available`
  | `start`, default `available` (today's behaviour — existing artifacts
  unchanged). `off` drops the reader menu's "Present" item entirely (`#present`
  still works — an explicit request is honoured). `start` makes the reader
  head (`/p/{s}` and `/v/{n}`, never `/raw`, `?raw=1` or `/review/frame`) enter
  presentation mode on load, deferred to `load` exactly like the `#present`
  fragment. Leaving the presentation (Exit/Esc) shows the plain document and
  does not re-enter until the page is reloaded — the auto-start check runs
  once, at initial load, never from the `hashchange` listener that re-enters
  on an explicit link. Storage: `artifacts.presentation text NOT NULL DEFAULT
  'available'` with a `CHECK` constraint (migration `0167`, amended — this
  branch is unreleased). Surfaces: `PATCH /api/artifacts/{id}` (`presentation`,
  `422 invalid_presentation` on an unknown value), `ArtifactOut.presentation`,
  `/p/{s}/meta`, `agnes artifact settings --presentation`, MCP
  `artifact_settings(presentation=...)`, and a "Presentation" select on the
  detail page next to Lifecycle/Valid until.

### Script

`app/web/static/artifacts/present.js` is idle until entered. It uses the inline-CSS
pattern (`present.css`, pinned).

**Content root.** It is `main` or `article` when exactly one exists, else `body`.
Agnes-injected nodes are excluded (reader menu, status bars, presenter chrome).

**Slide model.** Detection and hiding use the same model. The first rule that yields
at least 2 slides wins:

1. **Explicit marks.** Elements with `data-slide` or class `slide`, at any depth,
   as long as none contains another. Presenting slide *k* shows the path from the
   content root down to slide *k*, which is its ancestors. It hides every sibling
   off that path and every other slide. Ancestors stay visible, so wrappers and
   their styles survive.
2. **`<hr>` runs.** `<hr>` elements that are direct children of the content root
   split its children into runs. Markdown `---` renders as `<hr>`.
3. **Headings.** Headings that are direct children of the content root. The
   highest level occurring more than once opens a slide. Content before the first
   heading is slide 1.
4. **Otherwise one slide.** This also applies when a rule would need to split a single
   child element (for example everything wrapped in one `div` with no marks).
   In that case the presenter shows the whole document as one scrollable slide
   rather than guessing.

For rules 2–3, non-whitespace bare text nodes among the root's children are
wrapped in a `<span data-agnes-slide-text>` on entry, since CSS cannot hide a
text node. The spans are removed again on exit. No other node is moved, cloned
or re-parented. So live charts, `agnes-artifact.js` bindings and author scripts
keep their nodes.

**Hiding and fitting.**
- A class on `<html>` plus a per-node attribute hides everything that is not
  shown. The current slide is scaled down only when it overflows the viewport.
- On each page change and on `resize`, a `resize` event is dispatched on `window`,
  so chart libraries that initialised while hidden re-measure.
- Exit restores the scroll position, removes every attribute, class and wrapper,
  and leaves the DOM byte-identical to before entry.

**Detection is DOM-free and testable.** The rule logic takes a list of
node descriptors (`{kind, tag, level, isSlide, depth, parentIndex}`) and returns
slide ranges. It is exported on a global, the way `session_transcript_model.js`
is, and exercised through node from pytest (`tests/_transcript_js.py` pattern).

**Controls:**
- Right, Space and PageDown go forward; Left and PageUp go back; Home/End jump.
- Esc leaves full screen first, then the presentation. Esc is ignored while the
  reader menu is open, which keeps its own Esc handling (`reader-menu.js:~407`).
- A slide counter, previous and next buttons, and a slide list built from the first
  heading of each slide, else "Slide N".
- Focus stays in the presenter chrome while it is open.
- The UX mirrors the chat deck preview (#2919). No code is shared; that island
  renders PNGs on the main origin.

**Fullscreen under the sandbox.** Whether `requestFullscreen` works in the
opaque-origin `sandbox allow-scripts` document is verified in the browser during the
build and recorded in the PR. When it is refused, the presenter fills the window
and hides the "Full screen" button. The CSP and sandbox headers are not changed.

**Status bars in presentation mode:** the draft and expiry bars collapse to
a corner text badge ("Draft", "Expired"), tapped to reveal the full text.
"Data held" does NOT collapse — a viewer-mode hold is a security condition,
not merely informational, so it stays a full bar, placed above the
collapsible draft/expiry area, for as long as presentation mode is open;
the body-padding logic accounts for its height either way.

### Authoring guidance

- `docs/artifacts.md` gains a *Presenting* section covering the rules and
  `<section class="slide">`.
- The artifact-publisher skill/agent instructions in this repo gain one paragraph:
  when asked for a presentation, mark slides explicitly.

## Testing

- **Migration.** Upgrade and downgrade. Deleting an artifact or a user cascades its
  direct grants. Model export.
- **Access.**
  - A direct grant yields the level on every path in §1 Access.
  - The strongest of user, group and read wins.
  - Removal revokes.
  - Owner and admin are unchanged.
  - A direct human grant gives no agent/principal authority.
- **Sharing API.**
  - Users end state.
  - Omitted `users` and omitted `group_ids` each leave their side untouched.
  - `unknown_user`; service account refused.
  - `audience_exceeded` names an uncovered person; removing an uncovered person is
    allowed.
  - A forced failure mid-write rolls back all grants and the generation bump.
  - A data token minted before a grant change is refused after it.
  - Audit params.
- **Ownership transfer.** Takes the lock, bumps the generation, keeps grants. A
  concurrent transfer and share cannot leave a grant written by a non-owner.
- **People search.**
  - Length bounds, cap and exclusions.
  - `%` and `_` are matched literally.
  - Non-admin allowed, anonymous refused.
  - Rate limit.
  - Only three fields returned.
- **Telling the person.**
  - Email/Telegram/Slack on add or raise only.
  - Nothing sent after a revoke that lands before delivery.
  - A malicious title or name is escaped.
  - A send failure does not fail the PUT.
  - The "New" badge clears on first read.
- **Sharing-state projections.** A direct-only artifact is "shared" in the API, the list
  badge and the grouping bucket. An artifact reachable both directly and via a group is
  listed once.
- **Expiry.**
  - Refused on draft.
  - Final plus expiry set in one request.
  - Cleared on reopen, trash and restore.
  - Omitted vs null vs set, via API, CLI and MCP.
  - Date-only boundary.
- **Reader.**
  - The route matrix: which bar and presenter tags appear per route and state.
  - Raw forms byte-exact.
  - `/review/frame` still has no data token.
  - CSS byte-identity pins.
  - `_STATIC_FILES`.
  - Attribute escaping.
- **Presenter.**
  - Node-run detection fixtures, one per rule: nested explicit slides, bare text
    nodes, a single-wrapper fallback, headings of mixed levels, `<hr>` runs.
  - Browser acceptance by hand, recorded in the PR:
    - a chart on a hidden slide renders when shown;
    - resize;
    - exit restores the DOM;
    - Esc with the menu open;
    - fullscreen allowed and refused;
    - fragment entry;
    - CSP/sandbox headers unchanged.
- **Guards.**
  - MCP tool parity.
  - Audit catalog and route posture: the new route, and the transfer change.
  - CLI coverage and the `_EXEMPT` entry.
  - OpenAPI/API reference regenerated.
  - Contract/parity guards for the new PG-only table.

## Rollout

- Everything is behind the existing artifacts feature switch. There is no new flag.
- Postgres-only, like the rest of Artifacts.
- One `changelog.d/` fragment.
