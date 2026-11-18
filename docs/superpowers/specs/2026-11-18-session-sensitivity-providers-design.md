# Session sensitivity with swappable classifiers: design

2026-11-18. Builds on PR #7215 (TEAG-1724). Status: design, awaiting approval.

## Terms

- **Session**: any conversation that reaches Agnes: a Claude Code or Codex upload, a live telemetry
  session, a web chat, a Slack or Telegram conversation, an agent run.
- **Provider**: the black box that rates text. It answers "how sensitive is this" and nothing else.
  Two kinds: the **built-in provider** (runs inside Agnes on the instance's own model) and an
  **HTTP provider** (a service the customer hosts and is responsible for).
- **Rating**: one provider answer for one session: a status (`ok` or `error`), a score (0 to 100) and
  a decision (`yes` or `no`) per category, the extent of the session it covers, and versions.
- **Category**: a named question, such as `mnpi`, `personal`, `pii_high`. The provider defines them.
- **Action**: what Agnes does when a category's decision is `yes`: `restrict` or `erase`. Set per
  instance in configuration.
- **Checked extent**: how far into a session the latest `ok` rating reaches (an event position).
- **Chunk**: a piece of a session's text that a provider rates at once. Chunking belongs to the
  provider; Agnes only counts unrated characters to decide when to ask.

## Intent

Every Agnes instance can keep sensitive conversations away from people who must not read them, and
erase private ones, without trusting a model's output to open anything by mistake. Agnes owns the
rules: who reads what, when content is erased, what is audited, and what happens when rating fails.
The rating itself is a swappable black box, so a customer that must use its own model and questions
plugs in its own provider and owns it, and every other customer gets the built-in one.

## Goals

1. Every session that reaches Agnes is rated by the instance's provider. New sessions only; history
   stays closed unless a super admin backfills a date range.
2. Nothing in a session is readable by anyone before it is rated, except as the rules below allow
   (no exception today: see "Open for the customer call").
3. The rated part of a running session is readable under its decision; the unrated tail is hidden.
4. A provider error or outage never opens anything.
5. Swapping the provider is configuration, not code. The provider contract is versioned and documented.
6. Every rating can be reproduced from what Agnes stores (versions plus the provider's per-chunk details).
7. Ratings are visible to the session's owner (their own sessions) and to super admins (all), with
   scores, decisions and the rating date, through REST, CLI and MCP.

## Non-goals

- Agnes does not hold any customer's questions, thresholds or context text. They live in that
  customer's provider.
- Agnes does not build, host or support a customer's provider.
- No rating of content other than sessions (documents, tasks, meeting notes) in this change.

## Anti-goals (a failure even if it works)

- A session or part of one becomes readable because a provider failed, timed out or answered badly.
- Content is erased while the session is still running.
- A customer-specific word (company name, vendor, model) ships in Agnes.
- Rating cost grows with every hourly round instead of with new text.

## Constraints

- On-prem parity (`CLAUDE.md` rule 1): the built-in provider uses the instance's own model; the HTTP
  provider is any URL the operator configures.
- Configuration is live `instance.yaml` keys; the HTTP provider's credential is a vault row.
- Postgres-only app state (A3); rollout switch `session_sensitivity` stays (off by default).
- Live telemetry arrives while a session runs, so content is stored before it can be rated. "Closed
  until rated" replaces "rate before storing".

## Approaches considered

1. **Customer box as an HTTP service the customer hosts** (chosen, to be confirmed with the first
   customer). Clear responsibility; the customer wraps its module in a small web service.
2. Customer's package installed into the Agnes image: simplest call, but we ship and share
   responsibility for their code, and every customer's package rides every release.
3. A container Agnes runs beside itself: we operate it, it stays a black box, but it adds a runtime
   Agnes does not have for this purpose today.

The built-in provider implements the same contract in process, so Agnes's pipeline has one code path.

## Provider contract (version 1)

One call per rating round. Request:

```json
{
  "contract_version": 1,
  "content_type": "session",
  "content_id": "<opaque id>",
  "source": "claude_code | codex | telemetry | web_chat | slack | telegram | agent_run",
  "events": [
    {"position": 0, "role": "user|assistant|thinking|tool_call|tool_result|summary", "text": "<full text>", "at": "<iso time>"}
  ],
  "raw_lines": ["<original JSONL line>", "..."],
  "previous": {"chunks": [{"index": 0, "sha256": "<hex>", "chars": 7990, "details": {}}]}
}
```

- `events` are the whole session up to now, normalised by Agnes, with nothing truncated (tool calls
  and tool results in full). Secrets are already masked by Agnes's existing redaction.
- `raw_lines` is sent only for uploaded transcripts, where the original lines exist, so a provider
  that must match its own reference chunker can use them. Live telemetry has none.
- `previous.chunks` is what the provider returned last time, so a provider that keeps no state can
  skip chunks whose `sha256` it has already answered. A provider with its own cache may ignore it.

Response:

```json
{
  "status": "ok | error",
  "error": "<text when status is error>",
  "covered_through_position": 41,
  "categories": {"mnpi": {"score": 72.5, "decision": "yes"}, "personal": {"score": 3.0, "decision": "no"}},
  "extras": {"review": false},
  "versions": {"model": "...", "questions": "...", "chunker": "...", "scoring": "...", "thresholds": "..."},
  "chunks": [{"index": 0, "sha256": "<hex>", "chars": 7990, "details": {}}]
}
```

- `covered_through_position` is the last event the rating includes. Agnes never shows anything after it.
- `details` per chunk is opaque to Agnes; it is stored for audit and returned next round.
- Validation (Agnes side): `status` must be `ok`; every category must have a numeric `score` in
  [0, 100] and a `decision` of `yes` or `no`; `covered_through_position` must lie inside the events
  sent. Anything else is treated as `error`.
- Transport: HTTPS POST, bearer token from the vault, timeout and retries configurable (default 120 s,
  5 retries with backoff on 429, 5xx, network errors). The URL host goes through the same egress
  allowlist as other outbound LLM endpoints.

## Policy in Agnes

Configuration under `session_analysis.sensitivity` (live):

```yaml
provider: builtin            # builtin | http
http: {url: ..., timeout_s: 120, retries: 5}   # token: vault row
actions: {personal: erase, pii_high: erase, mnpi: restrict}   # unknown category with yes -> restrict
erase_hold_days: 7
owner_reads_restricted: true
triggers: {seal_chars: 8000, tail_after_minutes: 60, quiet_minutes: 30, min_tail_chars: 500}
error_after_attempts: 24
```

Decision per session from the latest `ok` rating: any category with `yes` and action `erase` gives
**erase**; otherwise any `yes` gives **restrict**; otherwise **normal**. Erase wins over restrict.

| State | Who reads | What happens |
|---|---|---|
| Nothing rated yet | Nobody | Wait for the first rating |
| `normal` | Readers as today, up to the checked extent; the tail is hidden | Re-rate on triggers |
| `restrict` | Super admin (super admin mode on); the owner if `owner_reads_restricted`; with the mode off, only the owner | Whole session, including parts shown earlier |
| `erase` | Same as `restrict` until erased | Erased after the session has ended (quiet) and `erase_hold_days` passed; usage metadata and ratings stay |
| Provider `error` | As before the error for the checked part; the unrated tail stays hidden | Retry next round; after `error_after_attempts` the session gets an error mark and only a super admin reads it |

- A running session never moves to a less strict decision on its own. After it ends, the final rating
  stands. A super admin can override any decision (existing override, audited).
- A person can restrict their own session (existing, adds only).
- Threshold changes are the provider's business. For the built-in provider, Agnes re-decides stored
  sessions from stored chunk details (existing re-decide, moved onto chunk details).

### When Agnes asks for a rating

A session is due when any holds: unrated text reached `seal_chars`; the oldest unrated event is older
than `tail_after_minutes` and the unrated text is at least `min_tail_chars`; the session has been
quiet for `quiet_minutes`. A worker sweeps due sessions every few minutes; cost grows with new text,
not with rounds, because unchanged chunks are not re-rated.

### Where the rules apply

One helper decides, per actor and session, what is visible: nothing, up to a position, or all. Every
place that shows session content uses it: the admin session viewer and downloads, search snippets,
per-user downloads, the analysis extraction view, chat history views of other people's chats, MCP
tools (through their REST routes), memory signals and proposal evidence. Session analysis (facets,
topics, memory capture) runs only on `normal` sessions and only on their checked extent.

### Backfill

`POST /api/admin/session-analysis/sensitivity/backfill {from, to}` (super admin, audited) queues
rating for sessions whose conversation ended in the range, after showing the number of sessions and
an estimated cost (the existing "Run now asks first with a cost estimate" pattern). A button on the
Sensitivity view calls it. CLI and MCP mirror it.

### Ratings view

`GET /api/me/sessions/ratings` (own), `GET /api/admin/session-analysis/sensitivity/ratings` (super
admin, all), `agnes sessions ratings`, and an MCP tool: scores, decisions, rating date, provider and
versions. Ordinary admins see only that a session is restricted or pending, never scores.

## What changes in PR #7215

- Scoring leaves the session analysis call (the call reads only 6,000 characters and no tool
  results). Sensitivity becomes its own job with the provider contract above.
- `session_classification` gains: provider, status, error count, checked extent, categories (score +
  decision), extras, versions. A new `session_classification_chunks` table keeps per-chunk details,
  and old rating rows are kept for audit on re-rating.
- Kept: the switch, the fail-safe, the readers already gated, super admin override, owner
  restriction, audit of restricted reads, the not-saved purge path (now "erase", after the session
  ends), the read filter on memory signals and proposal evidence.
- The built-in provider: chunked (8,000 characters), whole session, tool output included, the
  instance's model, generic questions and thresholds in configuration, a cache keyed on chunk hash +
  model + questions version.
- Coverage grows from client sessions to all sessions (chat, Slack, Telegram, agent runs).

## Settled after the builder check (designer's calls, open to correction)

1. **"Nobody" means other people's surfaces.** The people in a conversation (the uploader of a Claude
   Code session; every participant of a chat, co-session or channel) keep reading it where they took
   part, and an agent keeps reading its own history to continue. The rules apply to every surface
   that shows the session to someone else: admin viewers and downloads, search, analysis, memory,
   MCP. `owner_reads_restricted` and "restrict my own session" apply to each participant.
2. **PR #7215 is reworked in place** before it merges: the migration is rewritten, scoring leaves the
   facet call, no data migration from 0–1 scores is needed.
3. **The checked extent is tied to content, not to a position alone.** Agnes stores, with the extent,
   a hash of the normalised events up to it (and each event's stable id). If anything up to the
   extent changes (a merged upload, a re-upload, compaction), the extent falls back to the last
   unchanged event, the rest is hidden, and the session is due for rating at once.
4. **Turning the switch on hides derived data of unrated sessions too.** Facets, topics, aggregates,
   memory signals and proposal evidence from sessions without an `ok` rating are filtered out at read
   time (the existing filters), not deleted. Participants still read their own past chats (call 1).
5. **"Ended" means quiet for `quiet_minutes`; erase waits for the hold after that.** A conversation
   resumed before the hold ends cancels the pending erase and is rated again. A conversation resumed
   after it was erased continues as new content, rated like a new session; what was erased stays
   erased. Erase uses each kind's existing private-content path: the private mark and purge for
   client sessions, the private-chat path for chats and agent runs.
6. **Erase removes the provider's per-chunk `details` and `extras`** (they may hold excerpts). Kept:
   scores, decisions, versions, chunk hashes and sizes. A rating of an erased session can be shown but
   no longer re-derived; the audit document says so.

## Left to the builder

Table and column names, the worker's sweep interval, where the helper lives, the built-in
provider's question wording (generic, reviewed in the PR), how the viewer shows a hidden tail, the
order in which session kinds are wired (client sessions first).

## Open for the customer call (does not block building)

1. Whether the customer's provider is an HTTP service (assumed) and whether `raw_lines` is enough
   for their chunker parity check.
2. Whether the owner may read their own restricted session (default on, one setting).
3. Whether erasing personal and high-risk PII after the session ends and a hold is acceptable.
4. The vendor agreement for sending other users' sessions to their model.
