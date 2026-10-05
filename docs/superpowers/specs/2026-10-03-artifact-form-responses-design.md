# Artifact form responses — a document that collects answers as comments

Date: 2026-10-03
Status: approved direction, revised after an external review (GPT gpt-6-astra)

## Goal

An author (usually through their assistant) publishes an artifact that asks
its readers questions — a survey, a feedback form, ten yes/no or
agree/disagree questions plus free text. A signed-in reader fills the form
inside the document and presses **Save**; after confirming in an Agnes
window, the answer is stored as a comment under that reader's name. The
author's assistant later reads every answer and works with it.

## Decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | An answer is stored as a **document comment**, not in a new store. | Comments already carry identity, versions, rate limits, watches and REST/CLI/MCP read paths the assistant already uses. |
| D2 | Privacy of answers uses the existing `comments_visible=false` (each reader sees only their own; Editors see all). | Already enforced server-side; the author decides per artifact. |
| D3 | The payload is free-form text the author's script builds (Markdown, optionally with a fenced JSON block). Agnes does not know the questions. | No declarative schema needed now. |
| D4 | The consumer is the author's assistant. No in-document results view. | Stated outcome. |
| D5 | **Author code never holds a write credential.** Save opens an Agnes-owned confirmation window that shows the exact text and audience; only the reader's click there creates the comment, using the reader's ordinary reader-host session. | Author opt-in is not reader consent; author script can fire at load time, and an AI check of every version is costly and fallible. A trusted window makes consent real and removes view-as, ask-embed, token-scope and password-epoch questions from the design. |
| D6 | The answer travels to the window in the URL **fragment** (`#…`), never in a query string or a server-side draft. The window reads it and immediately strips it with `history.replaceState`. | A fragment is never sent to a server or logged and needs no new storage; the reader-host chrome pages carry `Cross-Origin-Opener-Policy: same-origin`, which rules out `postMessage` from the opener. |
| D7 | A per-artifact switch, `form_responses` (default **off**), lets the confirmation window accept answers for that artifact. Allowed for every `data_mode`. | Explicit author opt-in; the window refuses (with an explanation) when off. |
| D8 | Each confirmed answer is a new comment marked `origin='form'`. The current answer of a person is their latest **non-withdrawn** `form` comment; ordinary comments never supersede it. | Comments are append-only; "latest wins" over one origin is unambiguous. Withdrawing the latest answer makes the previous one current again. |
| D9 | No prefill of a previous answer in this version. | Prefill would hand author script the reader's historical comments (an unreviewed disclosure path). Can be added later behind its own design. |

## Reader experience

1. The reader fills the form and presses **Save** in the document. The
   document calls `Agnes.respond({title, body})` from the click handler.
2. The helper synchronously opens a new window at
   `https://<reader host>/p/<share_id>/respond#<payload>` (`payload` =
   base64url of `{"v":1,"title","body","version"}`). It returns
   `{opened: true}` or rejects with `popup_blocked` / `too_large` /
   `not_enabled`.
3. The window (an Agnes page, chrome headers, framing denied) reads and strips
   the fragment, and shows: the artifact title, "This answer will be saved as
   a comment under your name, *<name>*. Visible to: the authors and editors
   [and everyone who can open the document, when comments are visible]",
   the exact text (rendered through the one markdown sanitizer), and
   **Send** / **Cancel**.
4. **Send** posts to `POST /p/<share_id>/responses` (same origin, cookie
   session, passes `CsrfOriginMiddleware`). On success the window shows
   "Saved" with a link to the review page and closes itself after a short
   delay. The document is not told the result (no channel back); the form
   says "Confirm in the window that opened".
5. Not signed in: the window goes through the reader host's normal sign-in
   path, then shows the confirmation. Cannot comment (comments limited,
   view-as session, switch off): the window says why and offers nothing to
   send.

## Server side

### `GET /p/{share_id}/respond`

Agnes-authored page (`apply_chrome_headers`). Resolves the reader context
like the review page (password gate included). Renders the confirmation
shell; the payload is decoded client-side from the fragment. The page
embeds whether the reader may send (`form_responses` on, `may_comment`,
not `read_only`) and the visibility sentence.

### `POST /p/{share_id}/responses`

Body `{title?, body, version?}`. Refusals, in order:
- not signed in → `403 sign_in_required`;
- `ctx.read_only` (admin view-as) → `403 view_as_read_only`;
- `form_responses` off → `409 form_responses_disabled`;
- `_require_comment_gate` (same rule as every comment);
- body empty or over `artifacts.limits.form_response_max_bytes` (instance
  config, default 32 KiB — the fragment must fit a URL) → `422`;
- `version` not a live version → falls back to the head.

Creates a document comment through `ArtifactsService.create_comment(...,
origin="form")` — no repository bypass; the existing per-reader comment rate
limit applies once (inside `create_comment`).

### Helper (`app/web/static/artifacts/agnes-artifact.js`)

- New `Agnes.respond({title, body})` and `Agnes.formResponses()` (sync,
  whether the switch is on for this document).
- The helper tag is injected also when `data_mode='none'` and
  `form_responses` is on — without a data token, with `data-share`,
  `data-version` and `data-form-responses="1"`. Live-data calls keep
  rejecting as they do today on a document without data.
- For anonymous readers the tag is injected too (the window handles
  sign-in).

### Storage (one Alembic revision, PG-only)

- `artifacts.form_responses BOOLEAN NOT NULL DEFAULT false`.
- `origin TEXT NOT NULL DEFAULT 'comment'` (`comment` | `form`) on the
  comment-thread table. `comment` = written through the review page, API,
  CLI or MCP; `form` = confirmed in the form-response window.
- SQLAlchemy model in `src/models/artifacts.py`, repository projections, and
  the comment payload projections (REST, reader host, MCP, CLI) carry
  `origin`.

### Settings surfaces

`form_responses` is settable wherever `comments_visible` is:
`PATCH` settings (REST), `agnes artifact settings --form-responses /
--no-form-responses`, MCP `artifact_settings`, and the *People & access*
section as a third toggle ("The document may ask readers to send answers").
Editors and the owner may change it, like the other comment toggles.

### Reading answers

`GET` comments (REST, CLI `agnes artifact comments`, MCP) gain an
`origin` filter. The `artifact-publisher` skill gets a "feedback form"
recipe: build the form, call `Agnes.respond` from the click handler, turn on
`form_responses` and `comments_visible=false`, and summarise "latest
non-withdrawn `form` comment per author".

## Audit, docs, glossary

- `POST /p/{s}/responses` audits as the existing comment-create action with
  `origin=form`; audit posture declared for the new GET and POST (reader host
  `/_pub/...` paths); settings change audits as today.
- `docs/artifacts.md`: a *Form responses* subsection under Comments; the
  settings table; Security model note (author code never writes; fragment
  transport).
- `app/user_docs/` artifacts page: the toggle and the confirmation window.
- `GLOSSARY.md`: **Form response**.
- `changelog.d/` fragment.

## Testing

- Respond page: renders for a signed-in reader; shows the refusal state when
  the switch is off, comments limited, or view-as; chrome headers present.
- `POST /responses`: success creates a `form` comment as the session user;
  refused for anonymous, view-as, switch off, comments limited, oversize,
  cross-origin (`Origin: null` and foreign origins) by `CsrfOriginMiddleware`;
  rate limit charged exactly once.
- Latest-wins helper semantics are documented, not computed server-side.
- `origin` appears in REST/MCP/CLI payloads; filter works.
- Helper tag injected for `data_mode='none'` + switch on, absent when off.
- Invariants test green.

## Out of scope

- In-document results or aggregate endpoint.
- Declarative question schema.
- Prefill of a previous answer (D9).
- Anonymous answers.
- Telling the document whether the reader confirmed.
