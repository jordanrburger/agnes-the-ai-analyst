# Session sensitivity: what an auditor needs to know

What Agnes rates for sensitivity, when, where the text goes, who reads what
after each decision, what happens on errors, what is erased and what is kept,
and how a rating can be reproduced. It describes the shipped behaviour of the
`session_sensitivity` switch. The provider interface:
[`session-sensitivity-provider-contract.md`](session-sensitivity-provider-contract.md).
Routes, settings and screens: [`session-analysis.md`](session-analysis.md#session-sensitivity).

## Terms

- **Session**: one conversation. Two sources are rated: `analyst` (Claude
  Code and Codex sessions, uploaded as transcripts or sent as live
  telemetry) and `chat` (conversations held in Agnes: web chat, Slack and
  Teams direct messages and threads, API conversations, agent runs).
- **Provider**: what rates a session: the **built-in provider** (the
  instance's own model) or an **HTTP provider** the organization runs.
- **Rating**: one provider answer for one session: per category a score from
  0 to 100 and a yes or no, the versions it was made with and how far into
  the session it reaches.
- **Decision**: what Agnes does with a session: `pending` (not rated yet),
  `normal`, `restrict` or `erase`.
- **Checked part**: the events of a session that its last successful rating
  covered and that have not changed since.
- **Participant**: someone who took part in the conversation: the person who
  ran an analyst session; for a chat its owner, people who joined it, people
  who wrote in it, the owner and starter of an agent run in it, and the owner
  of the agent the conversation is held with.

## What is rated and what is not

| Rated | Not rated |
|---|---|
| Analyst sessions with one known owner whose first event is on or after the day rating started | Analyst sessions that started earlier, unless a super admin backfills a date range |
| Chats whose owner email belongs to an account, once they have a message on or after the day rating started, with their whole history, also when they started earlier | Chats whose owner email matches no account: they are never rated and stay closed to everyone but their participants |
| Private chats | Collaborative channel threads (read as before) |
| Tool calls and tool results in full, thinking, continuation summaries | Images and other non-text content: never rated, never shown to non-participants while the switch is on |
| | Telegram: it stores no conversations |
| | Analyst sessions their owner marked private, and sessions already erased |
| | A session id attributed to more than one account |

"The day rating started" is the moment a server-config save (the
`/admin/server-config` page or `agnes admin config apply`) turned
`session_analysis.sensitivity.enabled` on. When the switch is turned on in the
static `instance.yaml` instead, no save happens, and it is when the rating job
first ran with the switch on. Agnes records it once and keeps it: turning the
switch off and on again does not move it.

## When a session is rated

A rating run starts every 10 minutes, at most 500 sessions per run, and only
one run works at a time. It makes at most `concurrency` (8) provider calls at
once, shared by all due sessions: a built-in chunk call each, or one HTTP
request per session. New calls start for 8 minutes; a call already running may
finish until nine minutes into the run, and each session is saved as soon as
its calls are done. A
session is due when any of these holds (defaults, all set in `instance.yaml`
under `session_analysis.sensitivity.triggers`):

- its unrated text reached `seal_chars` (8,000 characters);
- its oldest unrated event is older than `tail_after_minutes` (60) and the
  unrated text is at least `min_tail_chars` (500);
- it has been quiet for `quiet_minutes` (30) and something in it is unrated;
- an event it was rated on changed (a re-upload, a compaction): the checked
  part shrinks to the last unchanged event and the session is due at once.

A session counts as ended once it has been quiet for `quiet_minutes`.

## Data flow

1. Agnes reads the session from where it is stored: the session store (live
   telemetry and uploads it has), the uploaded transcript files, or the chat
   messages. It normalises them into events, strips the client's injected
   reminders, replaces every known key shape with `<secret>` (in the events
   and in the raw transcript lines an HTTP provider receives) and keeps only
   whether it replaced one. The shapes are the built-in secret scan's (API
   keys, GitHub and Slack tokens, AWS access keys, whole private key blocks)
   plus JSON web tokens and shorter `sk-` and `ghp_` keys, so every key the
   scan finds is masked and counts. That result becomes the `secrets` category
   of the rating. The looser mask of earlier versions still runs first, so a
   word such as `task-management-service` reads `ta<secret>` as before but does
   not count. Each event's hash is taken over the text with only that earlier
   mask, so hashes and stored checked parts are unchanged by the upgrade and no
   session is rated again for it; the text sent and shown is masked more.
2. It sends the whole session to the provider: the built-in provider cuts it
   into chunks of up to `seal_chars` characters and sends each chunk it has
   not rated before (same text, model and questions version) to the model
   configured for session analysis, through the instance's own LLM routing and cost
   accounting; an HTTP provider receives one HTTPS (or allowlisted HTTP)
   request at the configured address, with a bearer token from the vault,
   and only when its host is on the LLM egress allowlist. The request names
   the source (`analyst` or `chat`) and, where Agnes knows it, the origin
   (`claude_code`, `codex`, `web_chat`, `slack`, `teams`, `api`,
   `agent_run`).
3. Agnes validates the answer. Anything malformed is an error (below).
4. Agnes decides. A `yes` on a category whose action is `erase` gives
   `erase`; otherwise a `yes` on a category whose action is `restrict`, or on
   a category with no action at all, gives `restrict`; otherwise `normal`.
   Actions `record` and `off` never change the decision. Shipped actions:
   `personal` and `pii_high` erase, `mnpi` restricts, `secrets` records.
5. While the session is running (not quiet), or when the rating covers only
   part of it, its decision never becomes less strict. Once it is quiet and
   its whole content is rated, the decision of the last rating stands.
6. Agnes stores the rating, the checked part and the provider's per-chunk
   details, and withdraws memory signals and improvement-proposal evidence
   already taken from a session that is now `restrict` or `erase`.

The provider only scores. Agnes alone decides, enforces, audits and erases.

## Who reads what

The rules apply to every place that shows a session to someone: the admin
session viewer and downloads, per-user downloads, search snippets, the
session analysis extraction view, the conversation corpus pull and push, an
agent run's transcript and text, feedback comments, memory signals and
proposal evidence, and the MCP tools that go through these routes. They are
checked in this order:

| # | Situation | Who reads the content |
|---|---|---|
| 1 | Switch off | Everyone who could before the feature existed. |
| 2 | The reader is a participant: the person who ran an analyst session, or a participant of a chat | The participant, in full, unless the decision is `restrict` or `erase` and `owner_reads_restricted` is off; then only a super admin (mode on) reads it. |
| 3 | Error mark (rating failed `error_after_attempts` times in a row) | A super admin with super admin mode on, the whole session, audited. |
| 4 | Never rated (`pending`) | Nobody else, super admins included. |
| 5 | `restrict` or `erase` (until erased) | A super admin with super admin mode on, the whole session, audited. With super admin mode off, nobody else. |
| 6 | `normal` | Everyone who could before, but only the checked part; anything after it, changed since, or never rated (images) is hidden. |

`owner_reads_restricted` and the participant rule act on the surfaces above,
which show a session to someone; a person's own chat window and the
download of their own session on the activity page stay as they are.
Under view-as, the participant rule follows the admin who is viewing, never
the person viewed: an admin viewing as a colleague reads the colleague's
sessions as any other admin would, also through the colleague's own
download links and chat pages: a chat the admin may not read in full is
hidden from them there, like a private chat. Listing those pages writes no
`restricted_read` event; only reading content does. A session whose transcript row carries no session id cannot
be rated, so search shows its owner a snippet and nobody else.

Other admins see that a session exists, its decision label (`pending`,
`normal`, `restrict`, `erase` or `error`) and never its scores. The owner of a
session and super admins see the scores. An admin cannot follow another
person's chat live (the admin live tail) while the switch is on, because live
content is never rated.

Session analysis (facets, topics, memory capture, the corpus push) uses only
sessions decided `normal` whose whole content is checked. So do the readers
built on it, which show counts, titles and question wording but never session
text:

- the memory use report (counts per memory item and item titles) and the memory
  use judge, which sends a chat's task summary and last answer to the session
  analysis model only while the chat's whole content is checked;
- the session analysis history and saved snapshots (counts per week and per
  Theme; a snapshot keeps the counts of the day it was taken);
- the owner digest and the Decision Owners' lists (open question wording,
  proposal and request titles; proposal evidence quotes stay withheld from a
  Decision Owner who does not curate the domain);
- the question inbox and the open questions offered in chat (question wording
  only, matched against the reader's own message).

The corpus push
sends chats in order and stops at the first chat still waiting for a rating;
during a provider outage a chat can wait through its whole error backoff
(days), and the push waits with it. That is deliberate: nothing unrated
leaves Agnes. Memory a participant captures on purpose from a chat (an
explicit capture, or an agent's capture during the conversation) is written
at once, before any rating, as an act of a participant.

## Erase

An `erase` session is erased by the daily retention sweep once it has been
quiet for `quiet_minutes` and `erase_hold_days` (7) have passed after that.
Before erasing, Agnes re-reads the session's latest activity: if it continued
after its last rating, the erase moves to that activity plus the same quiet
time and hold. A super admin's `erase` override sets the hold from the moment
of the override.

| Removed | Kept |
|---|---|
| Analyst: messages, tool calls and tool results in the session store, the uploaded transcript files and the raw telemetry batches (through the private-session path) | Usage metadata: token counts, times, tools used, cost |
| Chat: every message's text and parts (replaced by a placeholder), the title (replaced), its agent runs' prompt, summary and outcome, its turn outputs, uploads and exported transcript | Chat: message rows with role, time and token usage, the chat row, agent run metadata and usage records |
| Facets, memory signals and proposal evidence of the session | The rating: scores, decisions, versions, chunk hashes and sizes, the checked event keys and hashes, rating history |
| The provider's per-chunk details and extras | |

The built-in provider's answer cache (`session_sensitivity_answers`) is kept
too: it holds, per chunk SHA-256, model and questions version, only the scores
and the time the answer was stored, never text or a session id, so it reveals
no content of an erased session. It has no expiry.

A chat's text is replaced before its exported transcript is deleted, and the
transcript exporter writes nothing for a chat that is erased or due for
erasure (and removes what it wrote if the erase started meanwhile), so an
export written during the erase cannot bring the text back. Right before it
erases a session, Agnes re-reads its decision and skips it when it is no
longer `erase` (for example after a super admin's override). A rating that
was under way when the erase ran is still saved, but without the provider's
details and extras.

Erased content stays erased. An analyst session that continues after it was
erased stays private: only its owner reads the new part, and it is not rated
again. Erasure is retried on the next sweep when a step fails, and keeps
running while the switch is off for sessions already decided `erase`.

## Errors

A rating round fails when the provider answers with an error, times out after
its retries, sends something that breaks the contract, or leaves out a
category the configuration needs. A failure:

- keeps the previous successful rating and its checked part; a session never
  rated stays `pending` and closed to everyone but its participants;
- is retried after 10 minutes, then 20, 40 and so on, at most every 6 hours;
- after `error_after_attempts` (24) failures in a row gives the session an
  error mark: only a super admin reads it, and it is retried once a day;
- is cleared by the next successful rating.

No provider call, the HTTP provider's retries and waits included, runs past
nine minutes into the rating run; an HTTP round cut short is a failure like any
other. A built-in round whose chunk call failed or was cut short is saved as a
partial rating when the answered chunks, counted from the start of the
session, cover more events than the stored checked part (or the stored rating came
from another provider, model or questions version): the checked part
ends at the last event they cover, the chunks' answers are kept so the next
run asks only the rest, and everything after it stays hidden. Otherwise it is
a failure (backoff and error mark apply), and a session never rated keeps its
answered chunks for the next run. A partial answer of an HTTP provider that
covers no more than the stored checked part is a failure too.
An HTTP provider's answer larger than 5 MB is a failure too.

No failure, timeout or bad answer makes anything readable that was not rated.

## Reproducing a rating

Agnes stores, for every rated session:

- the provider, status, rating time, per category the score and decision,
  the provider's extras and versions, and the digest of the actions it was
  decided with (`versions.actions`);
- the checked part as a list of (event key, SHA-256 of role and text);
- per chunk: index, SHA-256 of the chunk text, size, and the provider's
  details;
- the earlier ratings of the session (provider, status, categories, versions,
  decision, time) each time it is rated again.

For the built-in provider the chunk details hold each chunk's scores, the
model and the questions version; the versions record the model, questions
version, chunker and scoring versions and a digest of the questions,
thresholds and aggregation. With the same session text the chunker produces
the same chunks (their hashes match), and the decision follows from the
stored chunk scores and the configuration. For an HTTP provider, reproduction
rests on its own versions and details.

After an erase the text and the provider's details are gone: the rating can
still be shown, but it can no longer be re-derived.

## Changing the configuration

- Changing an action re-decides every stored rating from its stored
  categories on the next rating run, without asking the provider again. A
  looser action reaches a running session on the first run after it ends.
  The first run after the upgrade that adds `secrets` does this once for every
  stored rating, because the shipped actions changed; ratings stored before
  it carry no `secrets` until the session is rated again. A `secrets` Yes an
  HTTP provider returned before that upgrade is not acted on, but it stays on
  the session and no later re-decision or rating makes that session's
  decision less strict, until an admin override.
- Changing a built-in threshold or aggregation re-decides built-in ratings
  from their stored chunk scores on the next daily retention sweep.
- Changing a built-in question needs `builtin.questions_version` raised;
  raising the version re-asks pieces of sessions that are rated from now on; to re-rate stored sessions, run a backfill for their date range.
- Changing the provider applies to the next rating; stored ratings stay.
- Running sessions never become less strict through a re-decision; super
  admin overrides and erased sessions are left as they are.

## Overrides and owner restriction

A super admin (super admin mode on) can set or clear a decision for one
session or chat. A person can restrict one of their own analyst sessions, and
any participant can restrict a chat they take part in (`agnes restrict-session
--chat`); a restriction only adds to the decision. A chat's restriction cannot
be removed by a participant: only a super admin's override changes it
afterwards, and no release deletes a row that holds an override. Both withdraw memory signals and proposal
evidence when the result is `restrict` or `erase`.

## Backfill

A super admin can rate earlier sessions: those whose conversation ended in a
window of at most 366 days. Agnes first shows how many sessions would be
rated, the expected number of chunks (from the average of stored ratings) and,
for the built-in provider, the estimated model cost; then the run queues and
continues by itself until the window is done. The count includes sessions
waiting in error backoff, which the run retries only when their wait is over,
so a backfill can rate fewer sessions than the estimate says.

## Audit events

| Event | When |
|---|---|
| `session_analysis.restricted_read` | A super admin reads the content of another person's `restrict`, `erase` or error-marked session, including the prompt and summary of agent runs listed from such a chat (one event per chat shown) |
| `session_analysis.sensitivity_override` | A super admin sets or clears a decision |
| `session.restricted_by_owner` | A person restricts or releases their own session, or restricts a chat they take part in |
| `session_analysis.sensitivity_rating.list_view` | A super admin lists every rating with scores |
| `session_analysis.sensitivity_backfill` | A super admin queues a backfill |
| `sensitivity.provider_key.read`, `sensitivity.provider_key.update` | An admin checks, or a super admin sets or removes, the HTTP provider's token (never its value) |
| `job.run` | A `session-sensitivity-rate` run |

## Switching it off

With the switch off, everything reads as it did before the feature existed:
no rating, no hiding, no live-tail refusal, and facets, topics, findings and
memory include every session again. Stored ratings stay, and an erase already
due still runs.

## Known limits

- Rows left by the earlier, unreleased version of this feature (on an
  instance that ran a build of it) keep their old state: they stay `pending`,
  or `erase` without a due date, and are neither rated again nor erased.
- Question wording copied out of a session before it was restricted stays
  where it was copied: in a settled question ask, a Decision Request made from
  the question and its notifications, like the title of a proposal. The
  memory signal it came from is withdrawn, so the open question itself and
  any ask still waiting disappear.
