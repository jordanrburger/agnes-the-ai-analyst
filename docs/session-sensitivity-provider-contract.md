# Session sensitivity provider contract (version 1)

This page is for an organization that rates its own sessions: it runs an
**HTTP provider**, a small web service that Agnes calls with a session's
text and that answers how sensitive the session is. Agnes owns everything
else: who reads what, when content is erased, what is audited and what
happens when a rating fails. How Agnes uses the answers:
[`session-sensitivity-audit.md`](session-sensitivity-audit.md). The feature
as a whole: [`session-analysis.md`](session-analysis.md#session-sensitivity).

Agnes does not host, build or support an organization's provider. The
built-in provider, which rates on the instance's own model, implements the
same contract inside Agnes.

## Terms

- **Provider**: the service that rates text. It answers "how sensitive is
  this" and nothing else.
- **Rating**: one provider answer for one session: a status, a score and a
  yes/no per category, how far into the session the answer reaches, the
  versions it was made with and the provider's per-chunk details.
- **Category**: a named question such as `mnpi`, `personal` or `pii_high`.
  The provider answers it; the instance's configuration says what Agnes does
  when the answer is yes.
- **Event**: one normalised piece of a session (a prompt, an answer, a tool
  call, a tool result). Agnes sends events in order, numbered by `position`.
- **Chunk**: a piece of text the provider rated at once. Chunking belongs to
  the provider; Agnes stores the chunks it is told about and sends them back
  next time.

## Turning it on

| Setting | Where |
|---|---|
| Use the HTTP provider | `session_analysis.sensitivity.provider: http` in `instance.yaml` (default `builtin`) |
| Address | `session_analysis.sensitivity.http.url`, an `http` or `https` URL |
| Timeout per attempt | `session_analysis.sensitivity.http.timeout_s` (default 120, 1 to 600) |
| Retries | `session_analysis.sensitivity.http.retries` (default 5, 0 to 10) |
| Compressed requests | `session_analysis.sensitivity.http.gzip` (default `false`); on, each request body is gzip-compressed and sent with `Content-Encoding: gzip` |
| Bearer token | the vault row `session_analysis/sensitivity/provider_token`, written with `agnes admin sensitivity-key set` (`PUT /api/admin/session-analysis/sensitivity/provider-key`) |
| Host allowed to receive session text | the provider's host must be on the LLM egress allowlist, `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` (the same list that gates `ai.base_url`); an empty list refuses every host |

The `session_analysis.sensitivity` settings are read when a rating run
starts, so a change applies from the next run without a restart. The bearer
token and the allowlist are read for each request. The feature itself needs the `session_analysis` and
`session_sensitivity` switches on and the Postgres app-state backend.

## The request

Agnes sends one `POST` per rating round, with `Content-Type:
application/json` and `Authorization: Bearer <token>`.

The request carries the whole session each round: every event, and for an
uploaded Claude Code session every original transcript line, so it grows with
the session. With `http.gzip` on, Agnes compresses the body with gzip and adds
`Content-Encoding: gzip`; session text usually shrinks to a fifth of its size
or less. The service must then decompress the body before it parses the JSON.
Turn it on only once the service accepts it: a service that cannot read it
answers an error, and the round counts as failed.

```json
{
  "contract_version": 1,
  "content_type": "session",
  "content_id": "0f6c1d2e-...",
  "source": "analyst",
  "origin": "claude_code",
  "events": [
    {"position": 0, "key": "f:5b1e...:0", "role": "user", "text": "Summarise last quarter's churn", "at": "2026-11-18T09:12:03+00:00"},
    {"position": 1, "key": "f:77a0...:0", "role": "tool_call", "text": "query {\"sql\": \"select ...\"}", "at": "2026-11-18T09:12:09+00:00"},
    {"position": 2, "key": "f:9c41...:0", "role": "tool_result", "text": "month,churned\n...", "at": "2026-11-18T09:12:11+00:00"}
  ],
  "raw_lines": ["{\"type\":\"user\",...}", "..."],
  "previous": {"chunks": [{"index": 0, "sha256": "3f2a...", "chars": 7990, "details": {}}]}
}
```

| Field | Meaning |
|---|---|
| `contract_version` | Always `1` for this contract. |
| `content_type` | Always `session`. |
| `content_id` | Opaque id of the session (an analyst session id or a chat id). Stable across rounds; use it as a cache key if you keep state. |
| `source` | `analyst` for Claude Code and Codex sessions (uploaded transcripts and live telemetry), `chat` for every conversation held in Agnes: web chat, Slack and Teams direct messages and threads, API conversations and agent runs. Collaborative channel threads are not rated. |
| `origin` | The finer kind of the session where Agnes knows it, else `null`: `claude_code` or `codex` for an analyst session held in the session store, `web_chat`, `slack`, `teams` or `api` for a chat by the surface it was held on, and `agent_run` for a chat produced by an unattended agent run (schedule, webhook, delegation, event or task). An analyst session known only from uploaded files has `null`. `telemetry` is reserved and not sent yet. Added within version 1; ignore it if you do not need it. |
| `events` | The whole session up to now, in order, never truncated: tool calls with their full input and tool results in full. |
| `events[].position` | 0-based index in this request. |
| `events[].key` | Agnes's stable id of the event. Opaque; it does not change between rounds while the event is unchanged. |
| `events[].role` | `user`, `assistant`, `thinking`, `tool_call`, `tool_result` or `summary` (the summary that starts a continued session). |
| `events[].text` | The event's text. A tool call is `<tool name> <JSON input>`. Images and other non-text content are not sent. |
| `events[].at` | ISO 8601 time of the event, or `null` when unknown. |
| `raw_lines` | For an analyst session with uploaded transcript files: their JSONL lines with known secret shapes masked (below), so a provider can run its own reference chunker on them. Empty for chats and for sessions that arrived only as live telemetry. |
| `previous.chunks` | The chunks of your last successful answer for this session, as you returned them (`details` included). Empty on the first round, and with empty `details` after the session's content was erased. A provider that keeps no state can skip a chunk whose `sha256` it has already answered. A provider with its own cache may ignore it. |

What Agnes does to the text before it sends it:

- known secret shapes (API keys, JWTs, personal access tokens, chat bot
  tokens, AWS access keys, private key blocks from header to footer) are
  replaced with `<secret>`, in the events and in each line of
  `raw_lines` (the placeholder keeps a line valid JSON); as in earlier
  versions, `sk-` followed by 12 or more letters, digits, `_` or `-` is
  replaced too, also inside a word (`task-management-service` arrives as
  `ta<secret>`);
- the client's injected reminder and hook blocks are removed from user and
  assistant text;
- empty events are dropped.

Everything else is sent as it was said, so the service receives other
people's conversations in full. Treat requests accordingly: no logging of
bodies you do not need, and the retention your organization agreed for this
content.

## The response

Answer `200` with a JSON object:

```json
{
  "status": "ok",
  "covered_through_position": 2,
  "categories": {
    "mnpi": {"score": 72.5, "decision": "yes"},
    "personal": {"score": 3.0, "decision": "no"},
    "pii_high": {"score": 0.0, "decision": "no"}
  },
  "extras": {"review": false},
  "versions": {"model": "m-2026-10", "questions": "4", "chunker": "2", "scoring": "1", "thresholds": "7"},
  "chunks": [{"index": 0, "sha256": "3f2a...", "chars": 7990, "details": {"scores": {"mnpi": 0.72}}}]
}
```

| Field | Required | Rule |
|---|---|---|
| `status` | yes | `ok`. Anything else (for example `error`) makes the round an error; Agnes records "provider reported an error" and does not keep your error text. |
| `covered_through_position` | yes | An integer position of an event in this request (0 to the last position). The rating covers the events up to and including it. Agnes never shows another person anything after it. |
| `categories` | yes | An object. Each key is a non-empty category name; each value has `score`, a finite number from 0 to 100, and `decision`, `yes` or `no`. |
| `extras` | no | An object, stored for audit and never shown to anyone through the API. |
| `versions` | no | An object of your version labels (model, questions, chunker, scoring, thresholds or any others). Stored with the rating and shown to the session's owner and super admins. Agnes adds its own `actions` key, so do not use that name. |
| `chunks` | no | A list. Each chunk has `index` (integer, 0 or more), `sha256` (non-empty string), `chars` (integer, 0 or more) and `details` (object or `null`). `details` is opaque to Agnes: stored for audit, sent back as `previous.chunks` and dropped when the session's content is erased. |

Agnes turns an answer into an error when any rule above fails, when the body
is not JSON or larger than 5 MB, or when a category it needs is missing. The categories it needs
are those whose configured action is not `off`; with the shipped
configuration that is `mnpi`, `personal` and `pii_high`
(`session_analysis.sensitivity.actions`). The `secrets` category is not one of
them: Agnes sets it from its own secret scan and never requires it from a
provider. You may still return it: a `secrets` `yes` from you counts as a `yes`
even when the scan found nothing, while your `no` never overrides a `yes` from
the scan. The stored entry's `by` says who said yes: `rule` (the scan, also on
a `no`), `provider` or `both`. With the action `off`, a `secrets` key you
return is ignored. The built-in provider's own `secrets` score never counts:
only an external provider's answer is merged. You may return more
categories: a `yes` on a category the instance has no action for restricts the
session. A `no` never restricts anything.

Agnes alone decides what a `yes` means. With the shipped actions, a `yes` on
`personal` or `pii_high` erases the session after it ends and a hold, a `yes`
on `mnpi` restricts it, and `erase` wins over `restrict`. Scores are stored
and shown; only `decision` drives what happens.

### Partial coverage

`covered_through_position` may stop before the last event, for example when
your service rates only complete chunks. Agnes then treats the events up to
it as checked and hides the rest from other people. An answer that covers no
more events than the checked part already stored is a failed round (backoff
and error mark apply), unless its `versions.model` or `versions.questions`
differs from the stored rating's. The session stays due:
Agnes asks again when its triggers fire, and once the session has been quiet
for `quiet_minutes` it asks on every rating run until the whole session is
covered. Cover the last event when the session is quiet, or the tail stays
hidden.

## Transport

- One `POST` per round to the configured URL, with the bearer token from the
  vault. No token saved, an empty URL or a host outside the allowlist makes
  the round an error without a call.
- Redirects are not followed: a `3xx` answer is an error.
- Timeout: `timeout_s` per attempt, and never longer than what is left
  before the rating run's call deadline, nine minutes into the run. The
  limit covers the whole attempt, reading the answer included: an answer
  still arriving when it passes is cut off and the attempt fails.
- Retries: on `429`, `500`, `502`, `503`, `504` and network errors, up to
  `retries` more attempts, waiting 1, 2, 4, 8, then 16 seconds between them.
  A `Retry-After` header in whole seconds replaces the wait, up to 60
  seconds. Any other non-`200` status ends the round at once as an error.
- Private addresses and plain `http` are allowed for an allowlisted host.
- Agnes sends up to `session_analysis.sensitivity.concurrency` (default 8)
  requests at once, one per session, and starts new ones for 8 minutes per
  rating run. A round, its retries and waits included, never runs past nine
  minutes into the run: a round cut short is an error for that session
  (counted like any other failure) and nothing opens. A slow provider rates
  fewer sessions per run; the rest waits for the next run.
- Size the service and its rate limits for that many requests at once, or
  lower `concurrency`: a `429` is retried as above, but every retry takes
  time from the same run.
- The answer body may be at most 5 MB; a larger one is an error.
- The request body is JSON, gzip-compressed with `Content-Encoding: gzip` when
  `http.gzip` is on.

## When Agnes calls

A rating run starts every 10 minutes while the switch is on. A session is
due when its unrated text reaches `seal_chars` (8,000 characters), when its
oldest unrated event is older than `tail_after_minutes` (60) and the unrated
text is at least `min_tail_chars` (500), or when it has been quiet for
`quiet_minutes` (30) with anything unrated. A session whose checked events
changed (a re-upload, a compaction) is due at once. Each round sends the
whole session, not only the new part. A run sends up to `concurrency`
sessions at once, each in its own request, and asks each session at most
once per run.

## Errors and backoff

A failed round (an error answer, a validation failure, a timeout after the
last retry) keeps the previous successful rating and its checked part. The
session is tried again after 10 minutes, then 20, 40 and so on, at most every
6 hours. After `error_after_attempts` failed rounds in a row (24) the session
gets an error mark: only a super admin reads it, and Agnes retries it once a
day. One successful answer clears the mark. A provider outage therefore never
opens anything; it only delays ratings.

## Testing a provider

1. Build a request by hand from the example above (or from your own
   conversation) and `curl` it to the service with the token, then check the
   answer against the response rules: every category Agnes needs, scores
   between 0 and 100, `covered_through_position` inside the events.
2. Point a test instance at it: set `provider: http` and `http.url`, add the
   host to `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, save the token with
   `agnes admin sensitivity-key set` and check it with
   `agnes admin sensitivity-key status`.
3. Hold a short Claude Code session or a web chat, wait until it has been
   quiet for `quiet_minutes`, and start a run with
   `agnes admin jobs enqueue session-sensitivity-rate`. `agnes admin jobs
   show <id>` reports how many sessions were rated and how many failed.
4. `agnes sessions ratings --all` (super admin; `--history --all` for earlier ratings; `--history` alone shows your own) shows the stored scores,
   decision, provider and versions. A session that never got a successful
   answer is not listed; one that did keeps its last good scores with status
   `error` after a failed round. Failures are counted as `errors` in the run's
   result.
5. Try the failure paths: answer `503` (Agnes retries), answer with a missing
   category (the round is an error and the session stays hidden from other
   people), and answer with a `covered_through_position` before the last
   event (the tail stays hidden and the session is asked again).
