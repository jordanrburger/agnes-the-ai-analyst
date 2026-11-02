# The reader host

Artifacts are served from their own host (`https://<reader host>`, e.g.
`hub.agnes.example.com`), separate from the main Agnes origin that holds
the management API. Use these routes to READ an artifact over HTTP —
especially one you cannot reach through the management API (see below).

## Published collections and Pages

New index/return navigation requires the default-off
`artifact_collection_reader` rollout under `artifact_knowledge_spaces`.
A collection uses its ordinary Artifact reader URL as the homepage. In
`authored` mode it serves the authored HTML/Markdown document, including its
ordinary design/content systems. In `index` mode it serves the trusted
caller-filtered member index; `?representation=markdown` reads the effective
Markdown counterpart. Reader `/meta` advertises
`collection.effective_markdown_url` for index mode; responses also advertise
the alternate and continuation links. An explicit effective representation
on an authored collection returns 404.

Ordinary canonical same-reader-host Artifact anchors on an authored homepage
are enhanced automatically with validated collection-return context. Version,
ordinary query parameters and fragment survive. Generated index links carry
context too. Follow returned links; do not manually manage numeric scroll,
offset or limit return parameters. A member remains an independently shared
Artifact at its canonical reader URL; an invalid optional parent context
falls back to the authorized standalone member without exposing the parent.
Each member's access and password are independent.

Named `/v/N`, raw/source/export and ordinary version reads retain authored
history, not membership snapshots. The effective index is a current read
carrying curation revision, not new stored author content. Main-origin
`artifact_collection_index` uses main-app access; reader-host reads apply
actual reader authentication, public-link policy and per-artifact passwords.
Never substitute one surface's access result for the other.

Pages keep their own stable IDs/history under parent permissions and use
the main-origin page API/tools. Their reader links are
`/p/{share}/pages/{page_id}` and `/p/{share}/pages/{page_id}/v/N`.
`/p/{share}/pages` lists available Pages; each Page has its own history, raw
HTML and Markdown export. `home` resolves to the original artifact homepage.
Resolve the owning artifact first, then the Page; a Page URL grants no new
access. HTML Page responses use the existing opaque sandbox and omit all
parent live-data and form-response helpers.

Collection links carry a normalized `collection_path` of at most eight
unique root-to-immediate-parent share IDs, plus legacy `collection` for the
immediate parent. Every edge is independently authorized; only a validated
suffix is shown. Ancestor links truncate that path. The root collection can
hide the normal-flow breadcrumb header; the optional document menu remains
independent. Page breadcrumbs append their owning artifact and current Page.
Copy/AI links retain the displayed Page version; Manage uses `page` and
`page_version` for Page identity, rather than a parent artifact version.
No live member-content embeds or recursive expansion. Full recipe and gates:
`knowledge-spaces.md`.

## Authentication

- A machine client sends the same personal access token as for the API:
  `Authorization: Bearer <token>`. No browser sign-in is needed.
- A `public` artifact needs no token at all.
- A password-protected public link: send `X-Artifact-Password: <password>`.
  Browsers get an unlock form instead. Editors reading with their own token
  do not need the password.
- Never put a token or password in a URL.

## Routes

| Route | Returns |
|---|---|
| `GET /p/{share_id}` | The head version as the reader sees it: your HTML streamed with Agnes's reader menu and live-data helper appended |
| `GET /p/{share_id}/raw` | The stored HTML exactly, nothing appended (`?download=1` downloads it as an attachment: a redirect to a short-lived store URL, or streamed through Agnes when the instance sets `artifacts.download_mode: stream`) |
| `GET /p/{share_id}/v/{n}` | One version (`?raw=1` without the reader menu) |
| `GET /p/{share_id}/export/markdown` | The head as Markdown (`?v=N` for another version) — see below |
| `GET /p/{share_id}/source` | The retained source: the author's Markdown, or, for HTML published without `markdown_source`, the HTML as escaped plain text |
| `GET /p/{share_id}/meta` | JSON: `title`, `status`, `visibility`, `head_version`, `head_mode`, `design_system`, `protected`, `expires_at`, `presentation`, `your_level`, `your_role` — readable even while password-locked |
| `GET /p/{share_id}/live` | JSON change pointer (`head_version`, `updated_at`, `versions_count`, `comment_threads`, `comment_replies`, `status`) for cheap polling |
| `GET /p/{share_id}/versions` | Version history JSON (`?format=html` for a picker page) |
| `GET /p/{share_id}/numbers` | The trusted "Check numbers" page for a document with verified metric queries: status, approver, data-as-of and expiry per number. A signed-in reader session is needed; the document's data token is not accepted |
| `GET /p/{share_id}/actions/{action_id}` | Redirects (303) to the trusted action page on the main site. Used by `<agnes-action>`; 404 while report actions are off |
| `POST /p/{share_id}/data/{name}/runs` | Run a verified-metric query with the reader's own filters, or a SQL query that declares `parameters` with the reader's own values (`Content-Type: application/json`): `{"filters"?, "time_range"?}` or `{"params": {"from": "2026-01-01", "to": "2026-03-31"}}`; `200` with the result or `202 {run_key, result_url}` to poll with `GET /p/{share_id}/data/{name}/runs/{run_key}`. Filters only for entries that opt in with `reader_filters` / `reader_time_range` and only for what the metric owner allows; params only within the declared bounds |
| `GET /p/{share_id}/diff/{a}..{b}` | Diff of two versions (`?format=unified\|json\|html\|visual`; `visual` is a side-by-side page for a person) |
| `GET /p/{share_id}/comments` | The comment threads you may see, plus `may_comment` |
| `POST /p/{share_id}/comments` | Add a comment (`Content-Type: application/json`): `{"body", "title"?, "version"?}` for a document comment, `{"body", "exact", "prefix"?, "suffix"?, "version"?}` for a passage comment |
| `POST /p/{share_id}/comments/{thread_id}/replies` | Reply: `{"body"}` |
| `POST /p/{share_id}/comments/{thread_id}/status` | `{"status": "addressed"\|"dismissed"\|"open", "addressed_in_version"?, "note"?}` — Editors; a comment's author may dismiss their own open comment |
| `GET /p/{share_id}/respond` | The confirmation window for a form answer; the answer rides in the URL fragment (never sent to a server). Opened by `Agnes.respond`, not called directly |
| `POST /p/{share_id}/responses` | Save the answer as a comment with `origin=form`, from that window, with the reader's session; a cookie-authenticated write must carry the reader host's own `Origin`; a PAT caller without a reader cookie may omit `Origin`, but one it sends must still be the reader host's. Errors: `403 sign_in_required`, `403 view_as_read_only`, `409 form_responses_disabled`, `422 form_response_empty`, `422 form_response_too_large` (limit 32768 bytes) |
| `GET /p/{share_id}/review` | The browser review page (select text to comment) |
| `GET /ds`, `GET /ds/{ref}` | Design-system gallery and style guide (see `design-systems.md`) |
| `GET /context`, `GET /llms.txt` | Machine-readable route and authentication description for any agent holding a link |
| `GET /skill`, `GET /agent` | This know-how as one Markdown document, and the matching subagent definition |

## Form responses helper

When the artifact's `form_responses` setting is on, the page's script gets
`Agnes.formResponses()` (true when on) and `Agnes.respond({title, body})`.
Call `respond` from a click handler or a form's `submit` handler after
`DOMContentLoaded`: it opens the confirmation window with `window.open`, and
nothing is stored until the reader presses Save. The sandbox refuses real form
submission, so the helper dispatches a synthetic `submit` event on the form
when a submit button is clicked. Enter in a form field sends nothing. It resolves `{opened: true}` and rejects with
`error.code` `popup_blocked`, `too_large` (the answer would not fit in a
URL), `not_enabled` or `invalid_body` (missing or blank `body`). The
document never learns whether the reader saved. `window.Agnes` exists with
this setting even without live data, so detect live data with `Agnes.data()`
(a `no_data` rejection means none), never by testing `window.Agnes`.
Recipe: `SKILL.md`, *Feedback form*.

## Markdown export

`/export/markdown` returns the author's own Markdown byte for byte when the
version has it (published as `markdown`, or as `html` with
`markdown_source`); otherwise a lossy conversion of the HTML, in which
charts, SVG and embedded images degrade to placeholders. The
`X-Artifact-Markdown-Source` header says which: `original` or `converted`.
Exports are rate-limited per artifact per client (default 20 per hour).

## When the management API says 404 but you have a link

Management access (MCP, CLI, `/api/artifacts`) needs a grant on the
artifact. A `public` link is readable by anyone, so a signed-in user
without a grant can open it on the reader host while `artifact_get(<link>)`
answers 404. In that case read `/meta`, `/export/markdown` and `/comments`
on the reader host with the user's token; the user may comment there too
when `may_comment` is true.

## How a page is served

A normal page streams the stored HTML with Agnes's helper markup appended,
under a sandboxing Content-Security-Policy without `allow-same-origin`: the
document gets an opaque origin, cannot read the reader's session, has no
storage, and can reach only the reader host itself (scripts and styles from
`/_static/`, fonts, and the live-data routes). What the policy allows is
listed in `visualizations.md`.
