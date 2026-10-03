# Artifact form responses — a document that collects answers as comments

Date: 2026-10-03
Status: draft for review

## Goal

An author (usually through their assistant) publishes an artifact that asks
its readers questions — a survey, a feedback form, ten yes/no or
agree/disagree questions plus free text. A signed-in reader fills the form
inside the document and presses **Save**; the answer is stored under that
reader's name. The author's assistant later reads every answer and works
with it (summarises it, folds it into the next version).

The document curates its own feedback loop; nobody has to select passages or
hand their notes to their own assistant.

## Decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | Answers are stored as **document comments**, not a new store. | Comments already carry author identity, versions, rate limits, watches, MCP/CLI/REST read paths, and the assistant already knows how to read them. No new table, no new read surface. |
| D2 | Privacy of answers uses the existing `comments_visible=false` setting (each reader sees only their own comments; Editors see all). | Already implemented and enforced server-side. The author decides per artifact. |
| D3 | The payload is free-form: the author's script decides the body (Markdown and/or a fenced JSON block). Agnes does not know the questions. | The form is whatever the author builds; a declarative question schema is not needed now. |
| D4 | The primary consumer is the author's assistant, not an in-document results view. | Stated outcome. A live summary in the document is out of scope. |
| D5 | A new per-artifact switch, `comments_from_document` (default **off**), lets the document post comments on the reader's behalf. Allowed for every `data_mode`. | Posting under a reader's name is a new capability; the author opts in explicitly. |
| D6 | In `data_mode='viewer'` the write channel is served under the same gates as viewer data: the version's publisher is an approved live-data author and the version passed the security check (or an Admin approved it). The security-check rubric gains two items. | A viewer document holds the reader's own rows; a comment the author can read is an egress channel for them. The existing check is the control, not a blanket ban. |
| D7 | Each Save creates a new document comment; the latest one per reader is the current answer. No comment editing. | Comments are append-only today; "latest wins" is trivially derived by the reader and by the assistant. |

## Reader experience

1. The reader opens the artifact. When `comments_from_document` is on and the
   reader is signed in and may comment (`_require_comment_gate`), the status
   bar shows one line: *This document can save your answers as a comment
   under your name.* (wording finalised against `GLOSSARY.md`).
2. The form calls `Agnes.myComments()` to prefill the reader's latest answer.
3. **Save** calls `Agnes.comment({body, title})`; the helper resolves with the
   created thread (`id`, `url`) or rejects with a typed code
   (`sign_in_required`, `comments_closed`, `rate_limited`,
   `not_enabled`, `disconnected`, `security_check_pending`).
4. An anonymous public-link reader gets no write channel; `Agnes.comment`
   rejects with `sign_in_required` so the form can say "sign in to answer".
5. The reader sees and can withdraw their own comments on the review page,
   as today.

## Author / assistant experience

- Turn the switch on: `artifact_settings` (MCP), `agnes artifact settings
  --comments-from-document`, REST settings, and a toggle in *People &
  access* next to the two comment toggles. Typically combined with
  `--comments-private`.
- Read answers exactly as comments are read today. Comments posted through the
  helper carry `origin: "document"` (every other comment is `"person"`) in every
  comment payload and a visible badge *Sent from the document* on the review
  page, so a summary can separate form answers from hand-written notes.
- The `artifact-publisher` skill gains a "feedback form" recipe: the helper
  calls, prefill, the privacy toggle, and how to summarise "latest answer
  per author".

## Mechanism

### Token

The sandboxed document has an opaque origin and sends no cookies, so the
helper authenticates with the existing reader-host data token. Today the
token is minted only when `data_mode != 'none'`
(`app/api/artifacts_reader.py`, `_live_data_tag` area). Change:

- Mint the token (and inject `agnes-artifact.js`) also when
  `comments_from_document` is on, for a signed-in reader.
- Add a claim `cw` (comment-write) set only when, at mint time, the switch is
  on and the reader passes the comment gate. Renewal (`POST
  /p/{s}/data/token`) re-derives `cw`; it is never copied from the old token.
- The data routes stay as they are; a `data_mode='none'` artifact with a
  token still answers `/data*` with the existing "no live data" response.

### Routes (reader host)

- `POST /p/{share_id}/data/comments` — body `{body, title?}`; creates a
  document comment on the head version as the token's subject. Every call
  re-verifies the token from scratch (as `/data*` does), re-checks the switch,
  `_require_comment_gate`, the rate limit (`_charge_comment`), and in
  `viewer` mode the D6 gates. Same body limits as document comments
  (200 KB). CSP `connect-src` already names the reader host — no change.
- `GET /p/{share_id}/data/comments/mine` — the reader's own threads (newest
  first, bounded), regardless of `comments_visible`.

Both go through `ArtifactsService.create_comment` / `list_comments` — no
repository bypass — with a new `origin="document"` argument persisted on the
thread.

### Storage

- `artifacts.comments_from_document BOOLEAN NOT NULL DEFAULT false`.
- `origin TEXT NOT NULL DEFAULT 'person'` (`person` | `document`) on the
  comment-thread table, existing rows `person`.
- One Alembic revision, PG-only (artifacts are PG-only).

### Helper (`app/web/static/artifacts/agnes-artifact.js`)

`Agnes.comment({body, title})`, `Agnes.myComments()`,
`Agnes.canComment()` (sync: whether the write channel is present). Shares the
existing token renewal and disconnect handling.

### Security check rubric (`src/artifacts/code_review.py`)

Add to the prompt for documents with the switch on:
- comments are posted only in response to an explicit reader action;
- a comment body never embeds rows obtained from `Agnes.data()` unless the
  form visibly shows them to the reader as part of the answer.

A version that fails is refused the write channel in `viewer` mode (D6). In
`shared`/`none` mode the check is not required (no reader-private data in
the document).

## Audit, docs, glossary

- Comment creation via the helper audits as the existing comment-create
  action with `origin=document`; the settings change audits as today.
- `docs/artifacts.md`: Comments → *Comments sent from the document*; the
  roles table and Security model (ART-4 unchanged: still only the reader host).
- `app/user_docs/` artifacts page: the switch and the reader notice.
- `GLOSSARY.md`: the switch's user-facing name.
- `changelog.d/` fragment.

## Testing

- Token: `cw` minted only with switch on + signed in + comment gate; renewal
  re-derives; anonymous gets no token.
- Route: refused with switch off, comments closed, rate limit hit, revoked
  access, rotated link; `viewer` mode refused until the version passes the
  check and while the author is unapproved; body limit enforced.
- `mine` returns only the caller's threads with `comments_visible=false`.
- `origin` surfaces in REST, MCP and CLI comment payloads.
- Invariants test still green (no repository bypass).

## Out of scope

- An in-document results view or aggregate endpoint.
- A declarative question schema.
- Editing or replacing a previous answer in place.
- Anonymous (public-link) answers.
