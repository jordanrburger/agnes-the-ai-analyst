# OTLP sessions in session analysis: finding and plan

**Status:** decisions ruled on 2026-11-05 (section 7), nothing built · code read at `origin/main` `4b3ab1dd62`
**Refs:** [TEAG-818](https://linear.app/keboola/issue/TEAG-818/session-analysis-v2-instance-specific-task-hierarchy-topic-findings), #4330, #4416 (SA2-16), #5731 (store-first), draft #6639

## The answer

**OTLP sessions already go through the pipeline.** #4416 added this on 2026-10-14. A session received over OTLP and owned by a person reaches every stage an uploaded session reaches, in one row per conversation, with no double count of its tokens.

**The privacy rules did not come along.** This is the main finding:

1. `session_content_export: false` governs `agnes push` only. Nothing governs OTLP.
2. When retention or an account purge removes an OTLP session, its facets and memory signals stay. For an uploaded file they are deleted.
3. A private mark that lands during the LLM call still leaves a live memory signal.
4. A JWT in a prompt reaches the database and the LLM. The upload path strips it.

The plan is mostly closing these gaps, plus measuring whether the default schedule keeps up.

## How this was checked

Invented sessions went through the real `ingest`, `project_session` and `run_facets_tick` on a throwaway Postgres 16, with a scripted extractor. No paid calls, no customer data, no production access.

- **Run:** decode, store, usage projection, facets, memory signals, retention prune, account purge, private mark, upload merge. Each privacy finding marked *probed* has a run behind it.
- **Read, not run:** topics, embeddings, taxonomy, failure issues, findings and skill drafts. They need the embeddings extra, and they read `session_facets` with no source filter.
- **Not checked:** real volumes on any instance, and what a real client sends when prompt logging is off.
- **Scenarios:** the script and its results are in [the probe scenarios](2026-11-05-otlp-session-analysis-probes.md).

## 1. One session through each stage

| Stage | OTLP | `agnes push` | Native chat | Where |
|---|---|---|---|---|
| Arrival | Yes | Yes | Yes, not over OTLP: chat credentials are refused | `app/api/otlp.py:146`, `:49`; `app/api/upload.py:204` |
| Secret scrub before storing | **No** | Yes, JWT shape, client side | n/a | `cli/commands/push.py:178` |
| Export policy | **No** | Yes | n/a | `cli/lib/upload_plan.py:124` |
| Store as events | Yes | On merge only | No, `chat_messages` | `src/session_telemetry/ingest.py:44`; `telemetry_merge.py:68` |
| Usage rows | Yes | Yes | Yes | `src/session_telemetry/projection.py`; `services/session_processors/usage.py:83` |
| Admin transcript and search | Yes | Yes | Yes | `app/api/admin_sessions.py:816`, `:823` |
| Waits for "finished" | 30 min quiet | File arrives at session end | 5 min quiet | `facets_store.py:21`; `docs/session-analysis.md:178` |
| Facets | Yes | Yes, or skipped if the store owns the file | Yes | `facets_store.py:81`; `facets.py:409-414`; `app/worker/kinds_session_facets.py:697` |
| Organization memory signals | Yes | Yes | Yes | `facets.py:474-486` |
| Personal memory capture | No | No | Yes | `src/corporate_memory/personal_capture.py:82` |
| Embeddings and Topics | Yes | Yes | Yes | `app/worker/kinds_session_topics.py:318` |
| Taxonomy, findings, skill drafts | Yes | Yes | Yes | `app/worker/kinds_session_taxonomy.py`; `app/worker/kinds_session_topic_findings.py:42`; `app/worker/kinds_skill_draft.py:130` |
| Recurring failure issues | Yes | Yes | Yes | `src/repositories/session_facets_pg.py:963` |
| Facet admin views | Yes | Yes | Yes | `app/api/admin_session_analysis.py` |
| Memory `delivered` usage | **No** | Claude Code only | Yes | `docs/session-analysis.md:775`; `app/api/upload.py:204` |
| Feedback and outcome rules | No | No | Yes | `facets.py:309-315` |
| Conversation corpus export | No | No | Yes | `src/conversation_export.py:680` |

A session reaches facets only with telemetry, a usage projection and an owner (`client_sessions_pg.py:781`). An unassigned session waits until an admin assigns its identity. A session owned by a system identity is marked processed at no cost and gets no facets.

## 2. Where the data differs

| Needed | What OTLP gives | Effect |
|---|---|---|
| Message text | Prompts and replies, when the client logs them. `agnes telemetry enable` turns this on | Same analysis as a file |
| Prompt logging off | Empty text: no call, no row (*probed*). A literal placeholder such as `<REDACTED>` **is billed and analysed** (*probed*) | Unverified which value real clients send. See slice 4 |
| Tool inputs and outputs | Present, but the facets ignore them on both paths | No difference |
| Tool errors | Per tool, from `success` | Failure issues work |
| Queued messages | **Missing** | A correction typed mid-task is lost until a file merges (`docs/session-analysis.md:74-76`) |
| Subagent turns | Present, left out on purpose (`include_agents=False`) | Matches what a file holds |
| Turn order | Rebuilt from time, rank and sequence | Fine on the fixtures; a late event re-offers the session |
| Identity | Personal token is verified. A shared token gives a claim, from `agnes.user` or the client's `user.email` | See privacy finding 5 |
| Session end | **None.** 30 minutes of quiet stands in | Each resumed burst is billed again |
| Delivered memory | **None.** The manifest travels only with an upload | Impact undercounts, already documented |

**Which stages make sense:** all of the current ones, because each works from text or facets, and OTLP has the text. No stage should be added or dropped for OTLP. Two stay out on purpose:
- subagent turns, because including them would make facets differ from the file path;
- feedback rules, because no thumbs exist on this corpus.

## 3. Duplicates

**One row, always.** Both paths key on `('analyst', <session id>)`. **Token cost does not double:** 71 input and 1,289 output before and after a merge (*probed*).

**The analysis LLM call can be paid twice:**

| Order | Calls | Why |
|---|---|---|
| File merges within the 30-minute quiet window | 1 | The store pass sees the merged session |
| Telemetry analysed, then file merges | 2 (*probed*) | The merge bumps the revision and `force=True` skips the cache |
| File analysed before the usage processor merges it | 2 (*probed*) | The file driver ran first |

The second order is likely common: a session left open for over 30 minutes is analysed, then uploaded when it ends. Each call is recorded truthfully in `llm_calls`, so cost reports are right about what was paid.

## 4. Privacy and access

Ranked. "Control" is the same probe on an uploaded file.

**1. The export policy does not reach OTLP.** *(Read in code.)* `session_content_export` appears nowhere on the server, and `agnes telemetry enable` never reads it. A person can set it to `false` and still have that workspace's sessions stored, readable by admins, analysed and mined for organization memory. `session_telemetry.required_for_groups` makes `agnes update` turn telemetry back on (`cli/commands/update.py:838`). The docs are accurate word for word, since they say `agnes push`, but someone who set it to `false` would reasonably expect otherwise.

**2. Analysis outlives its source.** *(Probed.)*

| Event | OTLP session | Control: uploaded file |
|---|---|---|
| Retention expiry | Facets and memory signal **stay** | Deleted |
| Account purge | Facets and memory signal **stay**, report says 0 facets | Deleted |

- **Control detail:** the facet deletion was probed. Signal deletion for files is read from `src/session_purge.py:278`.
- **Cause:** `_prune_month` (`client_sessions_pg.py:1643`) and `purge_owner` delete the session and its usage rows but never call `purge_session_analysis`.
- **Why it matters:** a facet row keeps the person's `user_id` and a summary of the task. A signal keeps a statement and an evidence quote in the person's words.
- **Scope:** retention applies only where `session_transcripts_days` is set. Account purge applies everywhere.

**3. A private mark can lose the race, and signals don't check it.** *(Probed.)*
- A mark during the LLM call leaves a facet row and a live memory signal with the statement intact.
- Facet reads hide the row. `memory_signals` reads have no private filter (`memory_signals_pg.py:984`), so the signal stays usable.
- `analyse` is shared, so uploads have the same race. OTLP is more exposed because the session keeps arriving.
- `analysis_candidates` has no private filter either. Once a marked session has a later slash command, it is billed one call on `<command-name>/x</command-name>`. Only the command name leaves. `iter_text_facets` then embeds the hidden row's text.

**4. Secrets reach the LLM.** *(Probed.)* An invented JWT in a prompt was stored in `client_session_events`, kept in `telemetry_batches` and sent to the extractor. `redact_text` removes the same string on upload. The 2026-10-03 spec says content is stored "as uploaded transcripts are today", which has been out of date since the client-side scrub in #753.

**5. Analysis trusts an unverified owner.** *(Read in code.)* With a shared token, `user.email` is what the client says it is (`ownership.py:118`). Candidates accept any owner. So whoever holds the shared token can attribute a session to a colleague, and the facets and memory signals carry that person's id. It matters most where memory counts distinct people.

**6. Two integrity gaps from session ids.** *(Probed.)* Both need the other person's session id, which is a UUID, so they are unlikely.
- A forged upload the merge refuses is analysed under the same key and **replaces the row**: `user_id` moved from the owner to the uploader. The docs promise a forged upload cannot erase a session's analysis, and this overwrites it.
- A mark by one person on a not-yet-seen id hides another person's later facets, because `not_private_sql` ignores who made the mark.

**What holds:**
- Facet and transcript admin routes all require `require_transcript_access`, the same for every source.
- A normal private mark erases content, facets and signals, and later content arrives scrubbed.
- OTLP refuses chat, agent and data-app credentials.
- Raw batches expire after seven days.
- Personal memory capture never sees OTLP.

## 5. Cost

All **estimates**. Inputs:
- about 3,000 input tokens at most: a 3.4k-character system prompt plus the 6,000-character transcript cap, at 4 characters per token;
- 2,000 output tokens, the figure the backfill estimate uses (measured p90 1,344-1,700, on Sonnet 5);
- a 1.5× multiplier for second calls and resumed bursts, which is a guess;
- prices from `src/llm_pricing.py`.

| Model | Per call | Per session (×1.5) | 170/day | 500/day | 1,000/day |
|---|---|---|---|---|---|
| Haiku 5.5 | $0.0013 | $0.002 | $0.34 | $1 | $2 |
| Sonnet 5.5 | $0.026 | $0.039 | $6.63 | $20 | $39 |
| Opus 5.5 | $0.052 | $0.078 | $13 | $39 | $78 |

Blank `session_analysis.model` means the instance's `ai.model`, so the model matters far more than the volume. Topics, findings and failure issues make no per-session LLM call.

**The default schedule may not keep up.** The store pass gets half the tick: at most 25 sessions and 75 seconds, hourly, one at a time.
- That is 600 sessions a day at most, and about 170 if a call takes 10 seconds (a guess).
- The store-first spec mentions about 100 active people. At five sessions each (a guess) that is 500 a day, so the oldest-first queue would grow.
- Setting `interval` to 5 minutes gives twelve times the room.
- Each run's audit entry records `store.capped`, but no status surface shows the waiting count, and I read no instance, so this is unmeasured.

## 6. Plan

Slices are in order and each lands alone. **None needs a migration**, so none takes a brain coordinator slot. Slices 1-4 are bug or security fixes, which need no rollout switch under `CONTRIBUTING.md`. The alternative in decision 1 would need a migration.

**Slice 1: analysis follows its source out.** When retention or account purge removes a store session, delete its facets, signals and proposal evidence, sparing ids another transcript still holds. Add an idempotent sweep to the retention tick for rows already orphaned, instead of a migration.
*Proves:* the OTLP probes match the upload control.

**Slice 2: a private mark always wins.** Exclude marked sessions from `analysis_candidates`. Re-check the mark in `analyse` before the facet upsert and before storing signals. Filter marks in `iter_text_facets`. Make a mark count only for the session's owner.
Anything that reads a merged file must check the private mark first, because `mark_private` leaves the file on disk (slice 8 reads one).
*Proves:* the mid-call probe leaves nothing; no paid call on a marked session; another person's mark hides nothing. Also closes the upload race.

**Slice 3: a server-side scrub.** Move the JWT redactor from `cli/lib/transcript_redact.py` to shared code and apply it where telemetry events are built, in `make_event`, covering `content` and the `command` attribute.
*Proves:* the token is absent from events and the extractor prompt. Raw batches keep it for up to seven days (decision 3).
*Reverses a stated scope line:* the 2026-10-03 ingest spec lists redacting secrets as out of scope, which decision 7 approves.

**Slice 4: small trust fixes.**
- Confirm on a laptop what Claude Code and Codex send with prompt logging off, then treat that placeholder as no text.
- Stop capturing organization memory from `client`-claimed owners, while keeping their facets (decision 4).
- Analyse a refused upload under its own `session_key`, so it can't replace the owner's row.

*Proves:* a placeholder session costs nothing; the forged-upload probe leaves the owner's row alone.

**Slice 5: the export policy reaches telemetry.** Behind a new switch `telemetry_honours_content_export` (`purpose="rollout"`, `default=False`, issue #4330), advertised to the CLI through `X-Agnes-Accepts` the way `agnes_private_everywhere` is. When a session starts in a workspace whose policy is `false`, the workspace's session-start hook runs the existing `agnes mark-private`. The server then treats the session as it treats any private session: content erased and kept out, usage kept, so a group's telemetry requirement is still met.
*Proves:* a workspace with `false` produces no content, no paid call and no signal, while its usage still counts. Needs a check on a real client that the session id reaches the hook, for Claude Code and for Codex.
*Limits:* content sent in the seconds before the mark is erased by it, not prevented. The policy file lives in the workspace, so sessions in other folders are unaffected, and for those `agnes telemetry status` should say so.

**Slice 6: measure, then decide on throughput.** Add the waiting count and oldest waiting session to the session analysis status, across REST, CLI, MCP and docs (additive, no switch). Read it on our dev instance. Change the cap or concurrency only if it grows.
*Proves:* whether the concern in section 5 is real.

**Slice 7: skip the paid repeat.** Record a hash of the rendered transcript in the `facets-store` ledger value, and skip extraction when a new revision renders the same text. Run only if slice 6's numbers and `llm_calls` show repeats are worth it.
*Proves:* a merge that changes no text makes no call. Re-extraction on every new revision is deliberate, because a late event can add an earlier turn without moving `conversation_end`. A hash of the rendered text still catches that case.

**Slice 8: a switch for OTLP analysis alone (decision 5).** Add `session_analysis_telemetry_sessions` with `purpose="kill"`, on by default, read on each tick, with its Instance settings field. An upload is still analysed while it is off, and nothing is analysed twice.

This is the design the off-switch session reports, approved by the Session analysis coordinator. Its code was not read for this plan, and the ledger marker is intended, not yet built or proven. The off-switch PR is the source of truth for this slice from here.

- **While off, the store pass keeps running.** A telemetry-only session is skipped with no ledger row and no call, so it waits. A session with `has_file` is analysed from the file on disk under the file driver's cache rule, not `force=True`, and the store pass writes its `facets-store` ledger row. A merged session therefore does not wait.
- **Back on.** A session is re-offered only if the store renders text the file lacks, for example telemetry that arrived after the upload. That row carries a marker in its ledger value. If the text matches, there is no second call. **Open for that PR:** a merged file can add earlier turns without moving `conversation_end`. The file driver's cache rule (`services/session_processors/facets.py:429`) can then skip them while off, and this back-on rule would not re-offer them, because the file holds the text. The design has to catch that case.
- **Other skips.** A session its owner marked private is skipped without reading the file, because `mark_private` leaves the file on disk. A missing or retracted file is skipped with no ledger row.
- **Re-extraction.** `POST /facets/analyst/{id}/reextract` answers 409 for any session with telemetry.

*Proves:* off means no paid call for a telemetry-only session while an upload is still analysed; back on, waiting sessions resume with nothing lost, and a file analysed while off is not paid for again unless the store holds text the file lacks.

**Not planned:**
- subagent turns in facets;
- queued messages, which a merged file already supplies;
- a `delivered` signal for telemetry-only sessions, which needs its own design.

### Coordination

- **Zdeněk's OTLP work:** store-first (#5731) is merged. Draft #6639 changes `ingest_group`, `append_group_in` and the drain, with projection batching and inbox sharding next. No slice changes those code paths. Slice 3 sits in event building, before both drain paths; Zdeněk should still see it, because it changes what gets stored.
- **Session analysis coordinator:** reviewed the summary and slice list, reports no collision with its work, and did not re-verify the gaps in code. The only decision to analyse OTLP sessions was the approval of #4416. No ruling covered their privacy, and nobody has decided whether `session_content_export` applies to OTLP.
- **Memory Coordinator:** owns `memory_signals` and the capture path. Tell it before building slice 2.
- **#3305 (draft, idle):** edits `src/session_purge.py`, a likely textual overlap with slice 1 but not a design conflict.
- **#6639's one-revision-per-group change:** safe for the ledger, which only compares revisions.

### Rulings to keep intact

- `user_stated_self` is never stored in `session_facets` or the capture ledger (#4482).
- A purge deletes `('analyst', T)` rows only when the caller owns T, and spares a store session held for someone else (#4416). Slices 1 and 4 must keep this.
- Failure issue reports carry only tool or category, counts and admin links, with no model text (#4483). No slice changes this.

### Code rules

| Rule | How the plan meets it |
|---|---|
| On-prem parity | Postgres, CLI and existing LLM config only, no cloud service |
| App state | No new repository or schema |
| Live config | No new environment variable; both switches are read on each call |
| Coupled surfaces | Slice 6 goes through REST, CLI and MCP; each slice updates `docs/session-analysis.md` and the user docs it changes |
| Changelog | One fragment per user-visible slice |
| Switches | Rollout switch for slice 5; kill switch for slice 8, on by default as decision 5 rules; the rest are fixes or additive, each saying so in its PR |
| Tests | Named regression tests for slices 1-3, from [the probe scenarios](2026-11-05-otlp-session-analysis-probes.md) |
| Nothing customer-specific | None here |

## 7. Decisions, ruled by Jordan on 2026-11-05

Jordan accepted all seven as recommended.

1. **How should the export policy reach telemetry?** The session-start hook marks the session private (slice 5). It needs no server or schema change and reuses tested erasure. Not chosen: a per-folder header from the telemetry helper, which also stops content before it is sent, but needs a new `otlp_inbox` column (a migration, so a brain coordinator slot), conflicts with #6639 and misses Codex and Windows; turning telemetry off for the whole machine, which is too blunt; changing the docs only, which leaves the gap.
2. **Who wins when a group requires telemetry but the folder says `false`?** The folder wins on content, the requirement wins on usage. People still count and their words stay out.
3. **Is seven days of unscrubbed raw batches acceptable?** Yes for now, because no route reads them and they are short-lived. Scrubbing them means rewriting the body the design keeps "as received".
4. **Should `user.email` claims feed organization memory?** No. Facets yes, memory only from a token, an upload, an admin assignment or `agnes.user`.
5. **Should admins get a switch for OTLP analysis alone?** Yes. Today `session_analysis.corpora` turns uploads and OTLP off together. Add `session_analysis_telemetry_sessions` with `purpose="kill"`, on by default (slice 8). An off-by-default rollout switch would stop analysis that has been running since October, so this is a deliberate exception to the usual default.
6. **Should slice 1's sweep run for existing orphaned rows on every instance?** Yes. It deletes only rows whose source is gone.
7. **Should telemetry content be scrubbed for secrets at all?** Yes, slice 3. The 2026-10-03 ingest spec left this out of scope, on the premise that uploads weren't scrubbed either, and they now are.
