# Ask Agnes in Artifacts — design

Status: proposed (2026-09-27). Decision record and visuals:
<https://artifacts.agnes.keboola.dev/p/tuYoRsN6kX2C2wOOa0PdhlVN>.

## 1. Goal

Two outcomes, one agent:

- **G1 — Ask about an artifact.** A signed-in reader opens an artifact, selects
  a passage, a table, a chart element or a rectangle, and asks a question. An
  Agnes agent answers relative to that selection, the document and its live
  data. The conversation is private to the reader.
- **G2 — The Agnes agent works with artifacts.** In the normal Agnes chat a user
  says "Pavel shared xyz with me, let's add to it". The agent finds the
  artifact, reads its content and live data, discusses it, and — with the
  user's approval — posts a comment or publishes a version. This is today's
  Claude Code artifact workflow, moved into the Agnes web UI.

Success: a reader goes from "what does this bar mean?" to a grounded answer in
one click without leaving the document's context; a user can complete the
"Pavel's artifact" loop from the Agnes web UI alone.

## 2. Decisions already taken (product)

| # | Decision |
|---|---|
| D1 | The author can **enable chat on an artifact** and optionally **pin an agent** to it (the author's own instructions). Independently, every signed-in reader can always "Discuss in Agnes", which opens the normal Agnes chat seeded with the artifact. |
| D2 | Only signed-in Agnes users. No chat for anonymous / public-link readers. |
| D3 | The chat next to an artifact (the *companion*) is **read-only**: it reads and talks. Writes (comment, version) happen in the normal Agnes chat, where approval cards already exist. |
| D4 | Internal instance; strict cross-document isolation is not a v1 goal. D3 removes the write channels; the output channel is closed by sanitising chat output (§7). |
| D5 | Live data is visible both in the framed artifact and to the agent, under exactly the rules today's reader page applies. |
| D6 | Conversations are private to the reader; the author never sees them. |
| D7 | Selection kinds: text / table cells, element pick (chart, bar, card), rectangle region. |

## 3. What exists (verified)

- ~50 `artifact_*` MCP foundation tools reach the default (kai-agent) chat
  runtime; non-read-only tools raise an approval card. The docker runtime has
  **none** of them (`cli/mcp/server.py`).
- No tool or main-origin endpoint returns artifact **content**
  (`artifact_get` is metadata; content is only on the reader host:
  `/p/{s}/source`, `/p/{s}/export/markdown`). `ArtifactsService.read_source`,
  `read_html_text`, `export_markdown` exist (`src/artifacts/service.py:1602-1670`).
- Live data: `LiveDataService` (`src/artifacts/live_data.py`) can run queries
  as a viewer (`refresh_viewer`, `_run`), but no endpoint runs **one named
  query as the caller**; `GET /api/artifacts/{id}/data` returns snapshots
  only in `shared` mode.
- The main origin already frames `/p/{s}/v/{n}/embed` via single-use embed
  codes (`POST /api/artifacts/{id}/embed-codes`, `artifacts.js:570-680`).
  `/embed` has `connect-src 'none'`, no data tail, no binding in its reader
  context.
- `review-helper.js` already captures a text selection in an opaque frame and
  posts `{exact, prefix, suffix}` to a parent; the server verifies quotes
  (`anchor_not_found`). It is appended only to `/review/frame`.
- `BuilderPreview` (`app/web/static/js/components/builder_preview.js`) is a
  reusable docked chat session (create with `profile`/`profile_context`,
  stream, approvals); the host page renders.
- `ChatProfile` has no tool policy; `profile_context` is accepted only by the
  agent-builder profile (`app/chat/profile_context.py`).
- Pinning an agent to an artifact has a precedent: `expiry_reminder_agent_id`
  (migration `0168`, owner-only, `service.py:868-898`). Running an agent as the
  **calling user** has a precedent: delegation (`ChatManager.handle_delegation`).

## 4. Architecture

```
Reader host (untrusted author doc)          Main origin (trusted)
┌─────────────────────────────┐            ┌──────────────────────────────────────────┐
│ /p/{s}  author HTML          │  link      │ /artifacts/{id}/ask   (companion page)    │
│  reader menu:                │──────────▶ │ ┌───────────────────────┐ ┌─────────────┐ │
│   • Ask Agnes  (chat on)     │            │ │ iframe /p/{s}/v/{n}/  │ │ chat panel  │ │
│   • Discuss in Agnes (always)│──┐         │ │  embed?c=…&ask=1      │ │ BuilderPrev.│ │
└─────────────────────────────┘  │         │ │  + data tail          │ │ read-only   │ │
                                  │         │ │  + ask-helper.js ─────┼─┼▶ selection  │ │
                                  │         │ └───────────────────────┘ └──────┬──────┘ │
                                  │         └──────────────────────────────────┼────────┘
                                  └──────▶ /chat?artifact={id}  (full agent, G2)│
                                                                                 ▼
                                   chat session (viewer identity, viewer budget)
                                   tools: artifact_read, artifact_query, … (MCP)
```

Why the companion page lives on the main origin, not the reader host: chat,
sign-in, budgets and approvals already live there; the reader host is
deliberately cut off from `/api` and the chat socket. Readers are always signed
in (D2), so the main origin costs nothing in reach.

## 5. Components

### 5.1 Content and data tools (G1 + G2 foundation)

**REST (main origin, `app/api/artifacts.py`)**

- `GET /api/artifacts/{id}/content?version=&offset=&limit=&representation=`
  — `_require_read`. `representation` is `agent` (default) or `source`.
  Returns `{version, representation: "author_markdown"|"converted_text"|
  "source_html"|"source_markdown", sha256, total_chars, offset, truncated,
  content}`. `representation="agent"` is the author's own Markdown when the
  version has it, else `text_of_html` converted to `"converted_text"`.
  `representation="source"` (Editor-only) is the exact retained HTML or
  Markdown, reported as `"source_html"`/`"source_markdown"`. Rate-limited
  like `export_markdown`. Never executes author JS or fetches linked
  resources.
- `GET /api/artifacts/{id}/data/{name}` — `_require_read`. Returns ONE named
  query's result **as the caller sees it**, never a fresh re-run by default:
  - `shared` mode → the stored snapshot (`LiveDataService.snapshot`);
  - `viewer` mode → that viewer's own cached result (`snapshot(...,
    viewer=caller)`), i.e. exactly the numbers the frame displayed. Only when
    the viewer has no cached result yet does it call `refresh_viewer`, which
    already applies every reader-page gate (approved author ART-3, per-version
    code review, cadence, daily charge, row cap) and deduplicates concurrent
    refreshes — so frame, selection and agent never charge three times.
  Returns `{name, description, columns, rows, row_count, truncated,
  refreshed_at, mode}`; `refreshed_at` is what the agent cites ("data as of").

Both endpoints, the MCP tools and selection grounding (§5.6) call ONE module,
`src/artifacts/agent_access.py` (`read_content`, `read_query`), which owns the
authorisation and gates; REST, MCP and the companion are thin adapters.
`read_content` also offers `representation="source"` (the exact HTML or
Markdown) to Editors, so a G2 edit is built on the real source with
`base_version`, never on converted text.

**MCP (`app/api/mcp/foundation_tools.py`, `read_only=True`)**

- `artifact_read(artifact_id, version=None, offset=0, limit=40000)`
- `artifact_query(artifact_id, name)`

`artifact_query` takes no `version` in phase 1: live data always follows the
head version's query manifest, whichever version the reader has open.

Both wrap their content in an explicit "untrusted document content" envelope
in the tool description and result.

**Docker runtime parity** — the docker runtime reaches content and data
through `agnes artifact read/query`; the stdio MCP tool set is closed (#1707
decision 8).

**CLI**: `agnes artifact read ID [--version N] [--offset] [--limit]` and
`agnes artifact query ID NAME` (REST×CLI×MCP sync-map row).

### 5.2 Artifact chat settings

Alembic `0170_artifact_chat` (PG-only, A3):

- `artifacts.chat_enabled BOOLEAN NOT NULL DEFAULT FALSE`
- `artifacts.chat_agent_id TEXT NULL` (FK-less, like `expiry_reminder_agent_id`)

Plumbing: `src/repositories/artifacts_pg.py` (select list, `_SETTINGS_WHITELIST`),
`ArtifactsService._SETTINGS_FIELDS` + validation, PATCH body in
`app/api/artifacts.py`, `artifact_settings` MCP args, `agnes artifact settings
--chat/--no-chat --chat-agent <slug|none>`, and a "Chat" block in the settings
panel of `artifact_detail.html`.

Rules:

- `chat_enabled` / `chat_agent_id` are changed by Editors.
- `chat_agent_id` may name only an agent the **setting user owns** (same rule
  as the expiry reminder). Cleared automatically if the agent is deleted.
- Instance switch `artifacts.chat.enabled` (`/admin/server-config`, default
  off) gates the whole feature; read on every call.

### 5.3 Read-only chat sessions (D3)

A new `ChatProfile.tool_policy: Literal["full", "companion"] = "full"`.
Enforcement is server-side, never in the prompt:

- **An explicit allowlist, not annotations.** `companion` permits exactly a
  server-owned list of Agnes tools (`artifact_read`, `artifact_query`,
  `artifact_get`, `artifact_versions`, `artifact_diff`, `artifact_comments`,
  `artifact_data`, catalog/metric read tools). Anything else — including a
  tool that merely claims `readOnlyHint` — is denied. Unknown = denied.
- **Bound to the session, not the profile text.** The policy is stored on the
  session row at creation and carried by every ticket minted for it; nothing
  the model or the context says can change it.
- **kai-agent only in v1.** The MCP forward (`POST /api/kai/mcp`) filters
  `tools/list` and refuses `tools/call` outside the allowlist; the engine's
  built-in shell/file/web tools and delegation are disabled for the session.
  On an instance without kai-agent the companion is unavailable (the menu
  item hides); "Discuss in Agnes" still works.

### 5.4 Companion profile and session

New profile `artifact-companion` (`app/chat/profiles.py`), `tool_policy=
"read_only"`, `profile_takes_context` → true:

- `profile_context = {artifact_id, version}` — only validated identifiers.
  `latest` is resolved once at creation; the session row stores artifact id,
  version, policy and (if pinned) agent id. Switching version starts a new
  session. Every turn re-checks: instance switch on, `chat_enabled`, caller
  still reads the artifact, caller owns the session.
- `render_profile_context` checks read access as the caller and renders a
  fixed template naming the artifact id and version, and instructing the agent
  to read the document with `artifact_read`/`artifact_query`. Titles, text and
  comments are never interpolated into the system prompt.
- `profile_subject_id = artifact_id`, so "continue your conversation about
  this artifact" can find the reader's last session.

Pinned agent: when `chat_agent_id` is set, the companion session is created
with that agent's instructions but **the reader's identity, grants and
budget**. The artifact's pin is the authorisation: the session may use the
agent iff the caller can read the artifact and the agent id equals the pin
(new branch next to `_resolve_agent_id` in `app/api/chat.py`). The agent's own
`selected` scope still narrows (effective = reader ∩ agent scope). The pin
grants the right to run the agent's **instructions** only — never its owner's
credentials, memory notebook, files or integrations — and the companion policy
applies on top. The pinning author gets no access to readers' conversations;
per-agent usage reports show counts and cost, never content.

"Discuss in Agnes" opens `/chat?artifact={id}` with the caller's default agent
and a full-policy session whose first system context names the artifact (a
second context-taking profile, `artifact-discuss`, same template, full tools).

### 5.5 Framed artifact with live data

`/p/{s}/v/{n}/embed` gains an `ask=1` mode (only redeemable via an embed code
minted for purpose `ask`):

- The embed code context carries a binding of a new kind `"code"`
  (`reader_auth._binding_holds`), validated like `code_binding_user`.
- `version_embed` appends `_data_tail` and `ask-helper.js`.
- `embed_csp` keeps `connect-src <reader host>` in ask mode (parity with
  `/p/{s}`), still `frame-ancestors <main origin>`.
- The data token is minted `read_only=True` as today; viewer mode still
  requires the approved-author and code-review gates. No new relaxation: the
  frame gets the rules of the reader page, nothing more.

### 5.6 Selection capture (D7)

New `app/web/static/artifacts/ask-helper.js`, appended in ask mode, posting to
`data-origin = main_origin()`. Parent → frame: `ask-mode {mode: "off"|"text"|
"pick"|"region"}`. Frame → parent (all bounded):

| Message | Payload |
|---|---|
| `ask-select` | `{exact ≤2000, prefix ≤64, suffix ≤64}` — text / table cells (logic shared with review-helper) |
| `ask-pick` | `{text ≤2000, query ≤64 \| null, keys ≤20, image ≤1.5 MB \| null, section ≤200}` — clicked element; `query` from the nearest `data-agnes-query` ancestor |
| `ask-region` | `{rect, text ≤4000, queries ≤10, images ≤3 × 1.5 MB}` — dragged rectangle |

Images: a `<canvas>` via `toDataURL`, an `<svg>` via serialisation to a PNG
in the frame; a region collects the text, bound queries and the canvas/SVG
charts it intersects — no whole-region screenshot in v1 (DOM `foreignObject`
cloning is not dependable). A tainted canvas or a failure yields no image and
the chip says "image unavailable"; text and data still go. The server
validates decoded dimensions as well as bytes. A spike under the real
sandbox/CSP in Chrome, Safari and Firefox is the first task of phase 3.

Data binding convention: an element carrying `data-agnes-query="<name>"`
(optionally `data-agnes-key="<row key>"`) declares which live query feeds it.
The data helper gains `Agnes.bind(el, name, key?)` to set it; the
artifact-publisher skill tells authoring agents to use it.

The companion page validates `event.source === frame.contentWindow`, the
schema and the caps, and renders the selection as a text-only chip. A frame
message only **stages** a selection; nothing runs or charges until the reader
presses Send in the trusted panel. `event.source` identifies the frame, not
trusted code, so every field is treated as a claim.

**Server-side grounding** (new `POST /api/chat/sessions/{id}/messages`
attachment kind `artifact_selection`, or the existing upload path for the
image): before the turn, the server

1. verifies `exact` occurs in the version text with the comment anchor
   check's normalisation (duplicates disambiguated by prefix/suffix) —
   mismatch → the quote is kept as "what the reader saw on screen,
   unverified" (dynamic text is legitimate);
2. validates each `query` against the version's manifest and resolves it via
   `read_query` as the viewer — the reader's own displayed snapshot, never the
   frame's numbers; `keys` are only a hint to the agent;
3. attaches images through the existing chat upload path.

The turn gets one "selection" block rendered by the server as untrusted data.

### 5.7 Companion page

`GET /artifacts/{id}/ask` (Jinja, `base_ds.html`, `require_resource_access`
on the artifact via the service's read check). Layout: frame left, chat right
(stacked on mobile). Toolbar: select mode (text / pick / region), version
chip ("v3 · switch to latest"), "Open in full chat". The transcript is
rendered with `renderMarkdownSafe`; remote images are not loaded
(`img-src 'self' data:` on this page). Built on `BuilderPreview` with
`sessionExtras = {profile: "artifact-companion", profile_context,
agent_slug?}`.

Entry points:

- reader menu: "Ask Agnes" when `chat_enabled`, else hidden; "Discuss in
  Agnes" always for signed-in readers (both plain links with `target=_blank`);
- the artifact detail page: an "Ask" button.

## 6. Data flow — "why is US so high?"

1. Reader clicks the US bar in pick mode → frame posts `ask-pick {query:
   "revenue_by_region", keys:["US"], image}`.
2. The page shows the chip; the reader types the question and sends.
3. The server verifies, runs `revenue_by_region` as the reader, and starts the
   turn with {question, selection block, image}.
4. The agent may call `artifact_read` for surrounding text; it cannot write.
5. The answer streams into the panel; nothing flows back into the frame.

## 7. Security

- The frame is untrusted: it sends pointers, the server resolves truth (§5.6).
- Companion sessions cannot write (§5.3), enforced in the MCP forward / gate.
- Output channel: sanitised Markdown, no remote image loads (`img-src 'self'
  data:`), and the companion has no network-capable tool (§5.3). A clickable
  link the model writes can still carry data if the reader clicks it; on an
  internal instance this is accepted (D4) and links show their full URL.
- Identity and budget are always the reader's. The pinned agent adds
  instructions, never authority.
- Viewer-mode data stays behind ART-3 + code review, in the frame and in
  `artifact_query`.
- Anonymous readers never reach any of this (D2); the menu items render only
  for signed-in readers.

## 8. Testing

- Unit: `run_one_as_viewer` gates; content endpoint representations,
  truncation, sha; settings validation (owner-only agent pin).
- API: new routes' RBAC (reader vs non-reader vs restricted principal), audit
  posture, rate limits; companion session creation with and without pin.
- Policy: the kai MCP forward refuses every non-allowlisted tool (write,
  unknown, `readOnlyHint`-claiming third-party) for a companion session;
  built-in shell/web/delegation unavailable; policy survives resume.
- Access: revoked artifact access mid-session, switched version, another
  reader's session id or attachment, disabled chat, replayed embed code.
- Embed: ask-mode CSP (`tests/test_artifacts_headers.py`), code binding, data
  token read-only.
- Selection: schema/caps rejection; forged quote → unverified; `query` rows come
  from the server not the frame.
- MCP parity test for the docker runtime; CLI commands.
- E2E (manual): the "Pavel" loop in `/chat`; the bar question in the companion.

## 9. Delivery

1. **Foundation (G2):** content + data endpoints, `artifact_read` /
   `artifact_query` (REST, MCP, CLI), docker parity, "Discuss in Agnes" menu
   link with `artifact-discuss` profile, skill update.
2. **Companion (G1):** settings + migration, `tool_policy`, companion profile
   and pinned agent, embed ask mode with live data, companion page, text
   selection.
3. **Rich selection:** capture spike, pick + region, image capture,
   `Agnes.bind`, grounding.

Out of scope: anonymous chat, writes from the companion, sharing
conversations with the author, reader-host-hosted chat.

## 10. Review

Second opinion (OpenAI gpt-6-astra, 2026-09-27) adopted: explicit tool
allowlist bound to the session; companion on kai-agent only; one shared
access module; displayed snapshot instead of re-run; Editor source for G2
edits; no `foreignObject` region screenshot; frame messages only stage;
privacy of transcripts from the pinning author.

## 11. Product questions

Answered by the PM on 2026-09-27:

| # | Question | Decision |
|---|---|---|
| P1 | Does a pin follow later edits of the agent? | Yes — the companion always uses the agent's current instructions. |
| P2 | Who enables chat and pins an agent? | Any Editor enables/disables chat; an Editor may pin only an agent they own, replacing any earlier pin. |
| P3 | What does "Open in full chat" carry? | The whole companion transcript, copied into a NEW full-policy session (the companion session is never upgraded in place). |
| P4 | What does the instance switch `artifacts.chat.enabled` turn off? | Only the companion. The G2 tools and "Discuss in Agnes" are available whenever Artifacts is enabled. |

Defaults taken without a question: answers explain the data the reader sees
(their displayed snapshot, with its "as of" time); when an image cannot be
captured, text + data are sent and the chip says so; links in answers stay
clickable and show their full URL.
