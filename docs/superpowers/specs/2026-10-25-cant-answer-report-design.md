# The Can't-Answer Report: telling the data admins what is missing

**Status:** Decided 2026-10-25 (§9). Design only; slice 1 is built separately.
**Date:** 2026-10-25
**Author:** Jordan Burger
**Refs:** TEAG-293. The *Missing data → Data admin, who is notified* row of the Company Brain Map. Builds on the laptop-provenance spec (#4767, rulings L9, L11, L15–L17), the owner-notifications spec (#4464, rulings R2, R3 and its stage S3) and the decision-log spec (#4407, §6.2–6.3).

## 0. In plain words

An agent sometimes cannot answer because Agnes does not have the data, or because nothing defines what the question asks about. Today it says so in its reply and the gap is forgotten. With this design it files a **Can't-Answer Report**: one tool call saying exactly what is missing. Agnes keeps the report and, for missing data, adds it to a **Data Request**, one per missing thing, which the admins see in their Inbox under **Needs you** and close once the data is in Agnes, or decline.

Example: a sales manager asks "How many refunds did we issue per country last week?" The agent finds only a monthly refunds table. It files a report: missing *data*, what is missing "daily refunds by country", the table it looked at `finance.refunds_monthly`. It tells the person "I've logged this for the data team." The admins get one Inbox item, "Daily refunds by country · Data isn't in Agnes · 1 person". Two more people hit the same gap that week; the item now reads "3 people". An admin adds a connector, resolves the request as *added*, and names the new table.

A report is not a **Source Gap**. A source gap says that what is written about data Agnes *has* is wrong or silent (the refunds table's description never says it excludes chargebacks). A Data Request says the data is *not in Agnes* at all. The two stay separate records, queues and words.

## 1. What already holds

| Ruling | Where | What it fixes here |
|---|---|---|
| L15 | #4767 | A separate tool, the Can't-Answer Report: MCP `report_cant_answer`, CLI `agnes report cant-answer`. It carries a gap, never answer text, and is the only producer of Data Requests. |
| L9 | #4767 | File and tell: the agent files on its own and says so in its reply. |
| L11 | #4767 | 20 reports an hour per person, 3 per conversation, one per question per session, counted in the database. |
| L16, L17 | #4767 | Every destination gates a report by its sources, per report; admins see all. |
| R2 | #4464 | A Data Request is an Improvement Proposal with `target_kind='data_request'` and behaves like a Certification Request: asking again adds a vote, resolving it tells the requester and voters. |
| R3 | #4464 | The "data admin" is the Admin group: tables have no owner, and data packages only free-text owner names. |
| S1 | #4464, on `main` | `admin_queue_notify` turns an admin queue into per-admin Inbox items and marks them handled. The #4464 design plans a `data_requests` queue for stage S3, but none exists in code yet; slice 1 adds it (§5). |

## 2. What a report records

| Field | Filled by | Notes |
|---|---|---|
| `question` | caller | The person's question in their words, ≤ 500 characters. |
| `missing` | caller | `data` or `definition` in slice 1; `knowledge`, `trusted_number` and `decision` in slice 3 (§7). |
| `what` | caller | A short name for the missing thing, ≤ 120 characters ("daily refunds by country"). It is the grouping key (§4). |
| `detail` | caller, optional | What the agent looked at and why it did not do, ≤ 500 characters. Never result values. |
| `table_ids` | caller, optional, data only | Registered tables that lack the data. Each must be one the caller can read; any other id is refused with `source_not_readable`, the same answer as for an id that does not exist. |
| `connector` | caller, optional, data only | The source system the person named ("Stripe"), ≤ 80 characters. |
| user, agent, credential kind, surface | server | The person the call acts for, the agent if one made it, and through which surface (`chat`, `mcp`, `cli`, `api`). A call that acts for no person is refused with `needs_person`. |
| session | server | The chat session, or the laptop `client` + `client_session_id` checked as `remember` checks them. |
| `sources` | server | The `table_ids` above, stored on the report (`declared` in #4767's terms). When #4767 phase 1 lands, the session's recorded reads join them. |
| destination | server | The Data Request (data) or the semantic-issue report (definition) the report went to. |

Every report is one row in a new Postgres-only table, `cant_answer_reports`. It is the record the rate limits count, the per-report sources live on, and the reporter's own list reads from. A report is **not** also an evidence row: evidence rows feed memory review, checks and the improvement agent, and a data request must reach none of them. The request's count (`support_distinct_users`) is recomputed from its reports on every filing and merge.

- **Sessions and limits.** The hourly limit counts every report of the person. The per-conversation and once-per-question limits apply when the call has a session (a chat session, or `client` + `client_session_id` from a laptop); a plain CLI or REST call without one counts only against the hour. "The same question" is the normalised `question` within that session; the repeat answers `recorded` with the first report's id. Over a limit, the call is refused with `cant_answer_rate_limited` (429), and the tool tells the agent to say the gap was **not** logged.
- **Whose access a `table_id` needs.** The credential making the call: an agent's scoped token is checked as that agent, a person's as the person, so a report never names a table through a wider identity than the one asking.
- **A definition report** is one `semantic_feedback` row of kind `issue` per report, with no `metric_id`, its comment "Nothing defines: <what>" plus the detail. It shows under the existing wrong-answer reports card and queue; it gets no grouping of its own.

## 3. Who can see it

The rule: **nobody learns from a report anything they could not read themselves.**

- **Admins** see every Data Request and every report in it, with its question, detail, sources and reporter (L16: admins see all).
- **The reporter** sees their own reports and, for each, the state of the request it went to (open, added, duplicate, declined) with the admin's closing note. They never see another person's report, the request's subject if someone else wrote it, or how many others asked.
- **Everyone else sees nothing**, including Memory Curators and Metric Owners. A data request is not a memory proposal: `sees_proposal` already refuses a curator any `target_kind` other than `memory`, and slice 1 makes the memory decide path refuse `data_request` outright, so applying one can never write memory.
- **The answer to the caller is the same whether the report started a request or joined one**: `{outcome: "recorded", report_id}`. Filing never reveals that someone else asked.
- **Per-report gating (L16, L17)** has nothing to hide in slice 1, because the only readers of other people's reports are admins. The sources are recorded from the first report so that the gate applies the day a non-admin owner can read a request (§7, slice 4).

The definition branch keeps to the same rule. It files a semantic-issue report with no `metric_id`, which goes to the admins' `semantic_reports` queue and never to a Metric Owner. A definition that exists but is wrong or silent stays `flag_semantic_issue`'s job, which the tool description says.

## 4. How duplicates group

**One open Data Request per missing thing.** Its key is `what`, normalised the way Certification Requests normalise a description (lower case, punctuation dropped, spaces collapsed). A partial unique index on the key over open data requests makes filing race-free: the first report creates the request, every later one joins it.

- The request's **count** is the distinct people who reported it (`support_distinct_users`), shown on the card and the admin tab; the admin tab also shows the number of reports.
- **The same question twice in one session** is one report (L11). The answer is still `recorded`.
- **Paraphrases** ("refunds per day by country", "daily refund counts per market") make separate requests in v1. An admin closes one as a **duplicate** of the other, which moves its reports and their people across. Model-assisted grouping is left for later, as SA2-15 does for open questions.
- **After a request closes**, a new report with the same key opens a new request. The admin tab shows the earlier one beside it.

## 5. Who owns it and how it reaches them

The owner is the **Admin group** (R3). Nothing finer exists to route to: tables have no owner, and data packages and connectors carry only free-text owner names.

The S1 notifier gains one new per-item queue, `data_requests`, which slice 1 registers as the #4464 design planned:

- `_Queue` row in `src/repositories/admin_queue_items_pg.py`: waiting means an open `data_request` proposal.
- `SignalSpec` in `app/web/admin_signals.py`: zone *Needs you*, severity `action`.
- Card: the request's subject; "Data isn't in Agnes" · N people. Link: the Data requests tab, `/admin/improvement/data-requests`. The card never quotes a question.
- Filing and resolving carry `@refreshes_admin_queue`, so the item appears and closes within seconds.

One Inbox item per request, not per report: a request that gains reporters updates its card's count and does not toast again.

**Amendment 2026-11-22 (TEAG-2425).** L15's "only producer" no longer holds. Session analysis adds a conversation stopped by missing data in which nobody filed a report, as a report with `surface = session_analysis` that carries only the facet's label and summary. Its person is counted but neither listed nor notified; its name and conversation link are shown only with Transcript access; and a request found only that way reaches the Inbox once a person reports it or two conversations hold it. Details: `docs/session-analysis.md`, *Data gaps become Data Requests*.

## 6. What closes it

An admin resolves a request on the Data requests tab, or with `agnes admin data-request resolve`, as one of:

| Resolution | Means | Stored as |
|---|---|---|
| **Added** | The data is in Agnes now. Optional `table_ids` name where. | proposal `applied` |
| **Duplicate** | Another open request asks for the same thing. Reports and their people move to it. | proposal `merged`, `merged_into` |
| **Declined** | Agnes will not bring this in. A note is required. | proposal `rejected` |

The Inbox item closes as handled by that admin. Every reporter gets an *Updates* notification, "Your data request was added / declined", with the note (slice 2). Nothing closes a request on its own: missing data stays missing until a person says otherwise.

## 7. Build slices

All behind one rollout switch, `cant_answer_reports`, off by default. Off: the MCP tool is hidden, the REST routes answer 404, and the tab is not shown.

1. **S1, the tool, storage and the owner's Inbox route.**
   - One Alembic revision: `cant_answer_reports`, and the partial unique index on open data-request keys.
   - `POST /api/cant-answer-reports` · `agnes report cant-answer` · MCP `report_cant_answer`, with the rate limits of L11.
   - The data branch to Data Requests, the definition branch to the semantic-issue queue.
   - Admin `GET /api/admin/data-requests`, `GET /api/admin/data-requests/{id}`, `POST /api/admin/data-requests/{id}/resolve` · `agnes admin data-request list|show|resolve` · MCP `data_request_list|get|resolve`.
   - The `data_requests` admin queue and card, and the Data requests tab on the Improvement page (the Source gaps tab's archetype).
   - Glossary, user docs and a changelog fragment.
2. **S2, the reporter's side.** `GET /api/cant-answer-reports` (own) · `agnes report cant-answer list` · MCP `cant_answer_reports_list`; the resolution notice to reporters; the workspace-prompt line telling agents to file and tell (L9).
3. **S3, the other branches.** `knowledge` to an Open Knowledge Question signal, `trusted_number` to a Certification Request, `decision` to a draft Decision Request (#4767 §5c), each carrying the report's sources.
4. **S4, the source gate for non-admin readers.** Once #4767's gate exists, any reader other than an admin (a finer data owner, a Metric Owner seeing a definition report) sees a report only if they pass its sources, and a request only through the reports they pass (L17).

## 8. Language

Through `agnes-domain-language`, in the slice 1 PR:

- **Can't-Answer Report** (new, Memory): "What an agent files when it cannot answer because something is missing: the question, what is missing and where it looked, never an answer. Each one goes to the queue for what is missing, such as a Data Request." _Avoid_: IDK tool, gap report.
- **Data Request** (new, Memory): "A request, gathered from Can't-Answer Reports, for data that is not in Agnes at all. One open request per missing thing: reporting it again adds the person to it. An admin resolves it as added, a duplicate or declined, and its reporters are told." _Avoid_: Source Gap (the data is there), data ticket.
- **Source Gap**: "wrong or missing in the data or in what is written down about it" becomes "wrong in the data Agnes has, or wrong or missing in what is written down about it", and _Avoid_ gains "data request (the data is not in Agnes)", so the two terms cannot overlap.

Tested against the neighbours: a table that exists but lacks the column asked for is a Data Request (that data is not in Agnes); the column exists but its description is silent is a Source Gap; the number exists but nobody vouches for it is a Certification Request; the organisation never decided what "active customer" means is an Open Knowledge Question. User-visible text says "admins", never "data admin", which the glossary does not define. The two new entries go in with the slice 1 code (the glossary takes nothing half-built); #4767 adds Can't-Answer Report as _(not built yet)_, so whichever PR lands second edits that entry rather than adding a second one.

## 9. Rulings

All decided on 2026-10-25, as recommended.

| # | Question | Ruling |
|---|---|---|
| C1 | Where do reports live? | **Their own table.** R2 stands: the request is an Improvement Proposal. Each report is a row in `cant_answer_reports`, never an evidence row, because the sources, the rate limits and the reporter's list need fields evidence rows do not have. The request's count of people is recomputed from its reports. A data request never reaches memory review, memory checks or the improvement agent. |
| C2 | What groups reports into one request? | **The normalised `what`, matched exactly**, with one open request per key. Admins close paraphrases as duplicates; model-assisted grouping comes later. |
| C3 | What does a reporter see? | **Only their own reports**, the request's state and the closing note. Filing always answers `recorded`; never a count, never anyone else's words. Memory Curators and Metric Owners see nothing. It is a security property and has a test. |
| C4 | Does slice 1 take the definition branch? | **Yes**, only for "nothing defines it", with no metric, so it reaches admins alone. |
| C5 | Source Gap's glossary entry | **Narrowed** to "wrong in the data Agnes has, or wrong or missing in what is written down about it", with "data request" under _Avoid_. The code that sorts source gaps into kinds is unchanged. |

Defaults, also decided:

- The owner is the Admin group (R3), every admin gets the item, and no finer route is built.
- A call that acts for no person is refused (`needs_person`).
- A `table_id` the caller cannot read is refused with `source_not_readable`, like an unknown one.
- The L11 limits are constants, not settings. Over one, the call is refused with `cant_answer_rate_limited` (429) and the agent says the gap was not logged.
- A report after a request closes opens a new request.
- Nothing closes a request automatically, and nothing expires.
- The memory decide path refuses a data request.
- The rollout switch `cant_answer_reports` is off by default.
- Slice 1 tells reporters nothing on resolution; slice 2 adds the notice.
- In slice 1 agents learn when to file from the tool's own description, which carries "file and tell" (L9); the workspace-prompt line follows in slice 2 with the other template changes.
- The builder's calls in §2: limits by session, the calling credential's access for `table_ids`, and one semantic-issue row per definition report.
- Whichever of this design's build and #4767 lands second edits the Can't-Answer Report glossary entry rather than adding a second one.

## 10. Tests (CLAUDE.md exceptions)

- **Basic coverage of the new feature:** two people report the same missing thing; one request exists with a count of 2, each admin has one Inbox item, resolving it closes the item.
- **Security:** a non-admin cannot read a request or another person's report; the answer is the same for a new and a joined request; a `table_id` the caller cannot read is refused exactly like an unknown one; the memory decide path refuses a data request; a curator cannot open one.

Everything else is verified by running it on a local Postgres instance: file from web chat, from Claude Code over MCP and from the CLI, and watch the admin Inbox.
