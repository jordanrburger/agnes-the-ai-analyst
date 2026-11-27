# Running `chat.provider: kai-agent` locally

The kai-agent turn engine lives outside this repository, so for a long time
`chat.provider: kai-agent` was the one provider nobody could exercise on a
laptop. The unit tests fake the engine with an in-process httpx transport
(`tests/test_kai_engine_provider.py`), which pins the SSE→frame translation but
never touches the wire, the manager, the WebSocket or the renderer. Everything
downstream of the provider had to be checked by hand, and a whole class of
defect hid in that gap — issue #1504 (tool calls rendered after the answer
instead of at their position) was one of them, plus a failed tool that rendered
with a success tick because the error verdict was being dropped on the frame.

`services/kai_engine_stub` closes the gap: a development stand-in that speaks
the engine's HTTP surface with scripted turns. No model, no Anthropic key, no
database. It is a **protocol fixture**, not a simulator — a turn's shape is
chosen by keyword from your message, so "reproduce the interleaved-tool-call
bug" is a typed sentence rather than a hand-rolled JavaScript injection.

> **Never enable this in a deployed environment.** It answers every turn with a
> canned script. It is gated behind its own compose profile so it cannot appear
> in a stack that did not name it.

## Local processes (no Docker)

Two terminals. The shared `KAI_HOST_JWT_SECRET` must match: the stub verifies
the host-minted session JWT exactly as the real engine does, so a drifted
issuer or a secret with a trailing newline fails here instead of only in an
environment you cannot debug from a laptop.

Terminal 1 — the stub engine:

```bash
KAI_HOST_JWT_SECRET=local-dev-secret KAI_STUB_HOST=127.0.0.1 .venv/bin/python -m services.kai_engine_stub
```

Terminal 2 — Agnes, pointed at it:

```bash
LOCAL_DEV_MODE=1 TESTING=1 AGNES_CHAT_ENABLED=true AGNES_CHAT_PROVIDER=kai-agent AGNES_CHAT_KAI_AGENT_URL=http://127.0.0.1:3000 KAI_HOST_JWT_SECRET=local-dev-secret .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 9000
```

Then open `http://127.0.0.1:9000/chat`. Confirm the wiring in the app's startup
log before you debug anything else:

```
chat.enabled: ChatManager started (provider=kai-agent, engine=http://127.0.0.1:3000, ...)
```

`AGNES_CHAT_KAI_AGENT_URL` exists because the default `chat.kai_agent_url`
names a compose service (`http://kai-agent:3000`) that does not resolve outside
the compose network, and because the local-dev flow deliberately runs without
an `instance.yaml`. It is also how you select the stub over the real engine's
name inside compose (see below). It follows the same env > yaml > default precedence as
`AGNES_CHAT_PROVIDER`.

Both processes are also registered in `.claude/launch.json`
(`kai-engine-stub` and `agnes-dev-kai`) for anyone driving the app through the
Claude Code browser preview.

## Docker Compose

The stub answers to the hostname `kai-agent-stub`. The default
`chat.kai_agent_url` (`http://kai-agent:3000`) names the REAL engine's
service, so point the app at the stub explicitly:

```bash
KAI_HOST_JWT_SECRET=local-dev-secret \
AGNES_CHAT_KAI_AGENT_URL=http://kai-agent-stub:3000 \
  docker compose --profile kai-stub up
```

The stub deliberately does not take the `kai-agent` name: compose merges
same-named services across the files in `COMPOSE_FILE`, so a deployment
overlay defining the real engine would inherit this stub's `command` and run
the real image as the fixture.

Pass `AGNES_CHAT_PROVIDER=kai-agent` in the app's environment, or set
`chat.provider: kai-agent` in the writable overlay
`${STATE_DIR:-$DATA_DIR/state}/instance.yaml` (what `/admin/server-config`
writes). A `chat:` block in `config/instance.yaml` is not read for chat
settings: the chat config is loaded from the overlay alone.

## Scenarios

The stub picks a turn shape by matching a keyword against your message
(`SCENARIOS` in `services/kai_engine_stub/api.py`). Anything unmatched gets the
default turn, which names the others.

| Type this          | You get                                                        |
| ------------------ | -------------------------------------------------------------- |
| `everything`       | EVERY renderable shape in one turn — a lone step, a group with failures in it, all four result renderers, both language arg panels, the full markdown vocabulary, and the sources / next_actions trailers. Start here when eyeballing the chat surface as a whole. (`approval` and `deliverable` stay separate: one blocks on a human decision, the other needs the sandbox file store.) |
| `interleaved`      | text → tool → text → tool → text; an MCP envelope and a 6-row table. The #1504 shape. |
| `composing`        | a tool call announced (`tool-input-start`) well before its arguments arrive — the gap where the wait indicator names the tool beside the dots instead of leaving a caret on a finished sentence |
| `wall`             | six CONSECUTIVE calls, three failing, before the first sentence — the #1974 shape: the tool-call group, the failure diagnosis on the header line, and an internal endpoint that must stay text |
| `table`            | a 400-row result, to see the preview cap and the "show all rows" route |
| `onenumber`        | a one-row, one-column query result, to see the answer's Pin to Home action |
| `fail`             | a tool that fails with `tool-output-error` — red card, its error on the header line |
| `notconnected`     | a tool that fails because the person has not connected their own account to a per-person connection — the failed step carries a **Connect …** link to `/settings/connections` |
| `approval`         | a `tool-approval-request`; the turn blocks until you Allow or Deny |
| `longcommand`      | an approval for a described Bash command of about 3,000 characters that ends in `rm -rf /data`: the frame carries its first 2,000 with `command_cut`, and the card must say it shows only the beginning |
| `askuser`          | an `AskUserQuestion` round-trip — the engine parks it on the approval channel and the provider must draw a QUESTION card, not an approval card (#2151); the turn resumes on your answer and ends with a `builder_patch` trailer |
| `builder`          | the agent builder's turn shape: prose, then the `builder_patch` trailer, then `next_actions`, split across deltas — type it on `/agents` to watch the configuration panel fill in from a streamed reply |
| `propose`          | the builder's PRIMARY channel: two `agent_builder_propose` tool calls (the second correcting the first) whose arguments the `/agents` page reads off the `tool_call` frames — the panel fills while the turn is still running |
| `error`            | a mid-turn engine `error` event after partial text             |
| `findfiles`        | a document search (`collections_search`) with seven files, one of them matched by name only, then a short answer — for the documents card under the answer |
| `markdown`         | a tool returning a markdown table, rendered as a real table    |
| `svgchart`         | a hand-written chart fenced as ` ```svg `, streamed in pieces — it must stay a code block while half-written and become the chart once its `</svg>` arrives, not stay markup |
| `tabular`          | a table the MODEL writes, streamed a few characters per delta — the header row must not flash as raw pipes and the table must be styled while it grows (TCRD-288) |
| `nextactions`      | the production tail: prose, then the `next_actions` and `sources` trailers — for the withheld-fence window, the mid-stream chips and the strip; its three `assumption:` lines cover a stated origin + rationale, an `origin: judgment`, and a legacy line with neither (the "origin not stated" badge) |
| `console`          | a rich box-drawing table, the shape `agnes query`/`agnes catalog` actually print — for the `<pre>` route that keeps its column alignment |
| `doc`              | a DOCUMENT-shaped answer — h1/h2/h3, numbered steps, fenced code, a bullet list, a table, a rule, a quote. Nothing to do with tool calls: it is the message body's own markdown rhythm, only judgeable on a real document |
| `preview`          | text → data-app preview tool → text → credentials tool → text, each result a render directive inside an MCP envelope — the split-pane / shareable-URL path. No card for either call, so the prose must still break at them, and neither may render as "Preview unavailable." |
| `deliverable`      | a turn that registers `outputs/report.docx` + `outputs/deck.pptx` in the stub's sandbox file store — for the **Files** overlay |
| `longanswer`       | thirty headed sections, comfortably over `COLLAPSE_THRESHOLD_PX` — the #2497 shape: does the "Show more" toggle actually reach the end of a clipped answer |
| `manysteps`        | twenty-two consecutive tool calls before the answer — the other #2497 shape: does a long run fold into one collapsed group instead of burying the answer under a wall of expanded cards |
| `remember`         | the chat agent proposes a note with `mcp__host__remember` ("Report volumes in hectolitres.", stated) and the provider answers the engine's approval request itself, so no card appears — for the line under the answer |
| `remember-observed`| the same call with `origin: observed` and a reason line |
| `remember-replace` | the same call carrying `replaces`, so the line offers to update an existing note |
| `hiddenstep`       | one paragraph, a step the chat never shows (`server_info`), then a second paragraph — the whole answer must arrive at once, not the first paragraph alone |
| `connectcard`      | a `mcp__host__connection_offer` result, so the connection card renders under the answer and asks Agnes for its real state; add `source=<MCP source id>`, `session=<this conversation's id>` and `name=<service>` to the message, and `kind=setup_needed` for the card an admin's chat gets when the source's member access is not set up |
| `change 'old' to 'new'` | a real edit turn in an artifact's Agnes panel: the stub fetches the session's workspace prompt, reads the page with `artifact_outline` (`working_copy: true`) and calls `artifact_edit` with `to: "working_copy"` through `/api/kai/tickets` and `/api/kai/mcp`, then quotes the receipt. `replace 'old' with 'new'` works too, and `change this to 'new'` changes the passage selected with "Ask Agnes to change this" |

The three `remember` scenarios cannot write a note, so the ids in the tool result come from your message: add `note=<id>`, `agent=<id>` and (for `remember-replace`) `replaces=<id>` anywhere in it, for example `remember-replace note=n1 agent=a1 replaces=n0`; absent tokens fall back to `stub-note`, `stub-agent` and `stub-old-note`. Add `status=active` to answer as an instance whose person saves automatically, so the line shows **Remembered** with **Undo** and **Edit** instead of the proposal.

The edit scenario is the only one that calls back into Agnes, the way the real
engine does: it mints the turn's tickets with the session credential from the
host JWT, fetches `GET /api/kai/workspace` to find the bound artifact (and
whether the person may edit it; a Reader gets "Only editors can change
this page. You can leave a comment for <owner>."), and calls the tools on the Streamable-HTTP passthrough. It raises the
engine's `tool-approval-request` before the edit, so the host's own approval
policy decides whether a card appears. It needs `KAI_STUB_HOST_URL` (the
launcher in `.claude/skills/verify-agnes-app` sets it to the app's URL) and
`KAI_BROKER_MCP_ENABLED=1` on the app. Only the operation is scripted: it is
read off the message instead of chosen by a model, and an ambiguous `old`
(text that occurs twice on the page) fails the way the server refuses it.

Knobs: `KAI_STUB_STEP_DELAY` (seconds between SSE records, default `0.35` so
the interleaving is visible to a human), `KAI_STUB_APPROVAL_TIMEOUT`,
`KAI_STUB_REQUIRE_AUTH=0` to accept any bearer while debugging the transport
itself, `KAI_STUB_FILES_ROUTES=0` to make the sandbox file routes answer 404
(an engine build that predates them — the chat's Files overlay must show the
"engine doesn't expose session files" notice instead of erroring).

### Verify the Files overlay

Type `deliverable`, then open **Files** in the thread header: the two rendered
documents must list (proxied from the stub's sandbox store, not from any host
directory) and download with `Content-Disposition: attachment`. Restart the
stub with `KAI_STUB_FILES_ROUTES=0` and the same overlay must degrade to the
honest unsupported notice.

## The real engine

The stub cannot exercise the real round trip — tickets, the workspace fetch,
the brokered LLM and MCP calls, a sandbox running tools. For that, run the
engine itself from source against your local Agnes:
[`kai-agent-real-engine-local.md`](kai-agent-real-engine-local.md).

## Automated coverage

`tests/test_kai_engine_stub.py` drives the stub through the real
`KaiEngineProvider` over a real socket (uvicorn in a thread — `ASGITransport`
buffers the response body, so a turn that blocks mid-stream on an approval
deadlocks under it). It pins the frame ORDER of an interleaved turn, the
approval round trip, the `is_error` verdict on a failed tool, and that the MCP
envelope reaches the client unflattened.

What it does not cover is the browser: the renderer is still verified by
opening the page. When you change `app/web/static/js/chat.js`, drive at least
the `interleaved` and `fail` scenarios by hand and check that text and cards
alternate in wire order, and that the failed card is red and open. Then
**reload the page** and check the transcript is unchanged — the turn's shape
is persisted as `chat_messages.parts`, so a reload that differs from the live
render is a bug in one of the two paths.

## Fidelity limits

Worth knowing before you trust a local result:

- **Scripted turns.** The stub never calls a model and never runs a tool, so it
  cannot tell you anything about prompt behaviour or tool semantics.
- **No transcript store.** The real engine keeps its own conversation history
  in Postgres and serves multi-turn context from it; the stub treats every turn
  independently. Agnes's own `chat_messages` persistence is unaffected and does
  work locally.
- **Tickets and the workspace fetch only in the edit scenario.** Every other
  scenario leaves `/api/kai/tickets` and `GET /api/kai/workspace` alone;
  `tests/test_kai_host.py` covers them from the host side.
- **A model-written title still needs a real key.** Auto-title asks Haiku
  directly, and without `ANTHROPIC_API_KEY` or a WIF configuration that call is
  skipped. The session is titled all the same — with a cut of your own first
  sentence (the deterministic fallback, TCRD-290) — so a sidebar title that
  merely echoes your message in local dev is expected, not a bug.
