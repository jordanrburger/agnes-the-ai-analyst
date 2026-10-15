# Telling the owner: notifications for findings that need a person

**Status:** Proposed, for review. Design only.
**Date:** 2026-10-14
**Author:** Jordan Burger
**Tracking:** TEAG-293. Blueprint v5 §04 ("What the loop fixes, and where each fix lands"), the rows *Missing definition → Metric owner, who is notified* and *Missing data → Data admin, who is notified*. Related: #4215 (needs-you surfacing, Padák/Evgeniia), #4042 (certification requests), #4414 and #4426 (source gaps), the data-request producer in the "I can't answer" spec (provenance and access session).

## 0. In plain words

Agnes already notices when something is wrong or missing. An agent flags a metric whose definition is wrong, the improvement agent finds a source gap, a person files a certification request. Today nobody is told: the finding waits on a page until someone happens to open it.

This design sends each finding to the person who has to act on it, in their Inbox under **Needs you**:

- **A metric's definition is wrong or missing something** → the **metric owner**. The owner can now decide it themselves.
- **Anything else that needs a person** (source gaps, certification requests, findings about metrics with no owner, and data requests once they exist) → the **admins**.

Nobody gets flooded. A metric owner gets **one Inbox item per metric**, however many findings arrive, and it comes back as new only when something new arrives. Source gaps reach each admin as **one item for the whole queue**. Every item is marked handled when the work is done, by whoever did it.

Example: an agent working with `revenue/mrr` finds that its description never says refunds are excluded, and opens a semantic-layer finding on that metric. The metric's owner, Alice, sees "Monthly recurring revenue: 1 proposed change waits on you" in her Inbox. She opens it, reads the evidence and approves the caveat. Her Inbox item becomes handled, and the next agent that reads the metric gets the caveat.

## 1. Rulings

| # | Question | Ruling | By |
|---|---|---|---|
| R1 | Who decides a semantic finding about a metric that has an owner? | The metric owner. Admins still can. Which of its evidence the owner sees is R5. | Jordan, 2026-10-14 |
| R2 | Are source gaps "data requests"? | No. A source gap is "what's written about the data is wrong or silent". A **Data Request** is "the data isn't in Agnes". Its first producer is the "I can't answer" tool's missing-data branch, stored as an Improvement Proposal with `target_kind='data_request'` and behaving like a Certification Request (votes, requester told). | Jordan (recommendation accepted), agreed with the producer's session |
| R3 | Who is a "data admin"? | The Admin group. Tables have no owner, and data packages have only free-text `owner_name`/`owner_team`, so there's nobody finer to route to. | Fact on `main` |
| R4 | Do owner items include metric approval reasons ("your approval needed", "approval lapsed")? | Open: asked on #4215. The design allows it with no rework (§4). | Padák |
| R5 | Does the owner see a finding's raw evidence excerpts? | **Open, for Jordan.** The excerpts come from *other people's* conversations and can quote table rows or SharePoint documents the owner may not be able to read. Recommended: until the source-access gate that #4344 and the provenance spec are defining exists, an owner sees an **evidence summary** (how many conversations, distinct people, when, which signal kinds) and not the raw excerpts. Admins see everything as today. Once the gate exists, owners see the excerpts it allows. The alternative is raw excerpts now, as R1 first said. | Jordan |
| R6 | Are memory curators and admins told about pending memory proposals, and is there a weekly digest? (Vašek, #4314 comment point 3) | **Decided** (U5-3): one Inbox path and no email digest for now. Each admin and each Memory Curator gets one rolling item, "Memory review: N waiting", counting only proposals they may decide, which comes back as new when N grows. Admins get it from a queue in `ROLLED_UP_QUEUES`. Curators who aren't admins get it through `announce_count`, because the admin notifier only reaches admins. The unified-memory session builds it after S1, with no change to this design. | Jordan, 2026-10-15 (U5-3) |
| R7 | Are curators told about open questions in their domains? (Memory Coordinator, 2026-10-15) | **Open, for Jordan.** Open Knowledge Questions carry no domain, and only admins can list, answer or dismiss them (`require_admin` on every route), so a per-curator "N open questions in your domains" needs two changes: questions get domains, and curators may answer in their domains. That's a permission change. This spec ships the admin half (§3, `open_questions`) under U5-3's one-Inbox-path ruling. The curator half would reuse `announce_count` with no change to this design, once questions have domains. | Jordan |

Conservative defaults taken without asking (say if any is wrong):

- Owner notifications follow the `metric_governance` switch. With it off, owners are ignored and everything goes to admins.
- A finding routed to an owner is **not** also an admin Inbox item. Admins still see it on their pages and can still decide it. If the owner leaves, is deactivated, or the metric loses its owner, the finding moves into the admin queue on the next run.
- Inbox text never quotes evidence or the proposed text. It carries the metric's name, counts and a link only.
- No new setting. No new MCP tool: an agent never curates, and notifications are for people.

## 2. Routes

| Finding | Where it lives today | Goes to | One Inbox item per | Link |
|---|---|---|---|---|
| Semantic finding on a metric with an owner | `improvement_proposals`, `target_kind='semantic_model'` | Metric owner | owner × metric | `/metric-catalog/<metric_id>` |
| Report that an answer looked wrong, naming a metric with an owner | `semantic_feedback`, `kind='issue'` | Metric owner | owner × metric (same item as above) | same |
| Semantic finding with no metric owner (dataset, field, relationship, glossary, model, or an unowned metric) | as above | Admins | finding | `/admin/improvement/proposals/<id>` |
| Report with no metric, or an unowned metric | as above | Admins | report | `/admin/semantic-layer?tab=feedback` |
| Source gap | `improvement_proposals`, `target_kind='source_gap'` | Admins | the whole queue ("7 source gaps waiting") | `/admin/improvement/source-gaps` |
| Certification request | `semantic_feedback`, `kind='certification_request'` | Admins | request | `/metric-catalog/requests` |
| Data request (when its producer lands) | `improvement_proposals`, `target_kind='data_request'` | Admins | request | its admin tab |

**How a finding names its metric.** A semantic finding addresses one object as `<model_id>#metric:<name>/<attribute>` (`src/semantic/addresses.py`). `submit_finding` records the metric's `metric_definitions.id` in the proposal's payload as `metric_id`, computed with `projected_metric_id(source, source_ref, model, name)`, the writer's own formula. A finding on any other object has no `metric_id`. A report already has a `metric_id` column. Ownership is read live from `metric_owners` on every run, never copied, so reassigning an owner moves the work.

## 3. Admins: four new queues in the existing notifier

`app/services/admin_queue_notify.py` already turns admin queues into per-admin Inbox items. It skips repeats, rolls the queue's existing backlog into one item at rollout, marks an item handled with who did it, and closes items for someone who stops being an admin. It runs every 5 minutes, plus a refresh queued after each decision (`refreshes_admin_queue`). This design adds queues to it and builds no new mechanism.

| Queue key | Waiting means | Card |
|---|---|---|
| `source_gaps` | an open `source_gap` proposal | **rolled up**: one item per admin, "N source gaps found in conversations", that comes back as new when N grows |
| `semantic_findings` | an open `semantic_model` proposal with no live owner route | the object's name; "Proposed change" · who found it |
| `semantic_reports` | `semantic_feedback.kind = 'issue' AND status <> 'resolved'`, with no live owner route | the question, shortened; "Answer looked wrong" · reporter |
| `certification_requests` | its own predicate, `kind = 'certification_request' AND status <> 'resolved'` (the certification-requests repository's `OPEN_PREDICATE`); it never overlaps `semantic_reports` though both read `semantic_feedback` | the question, shortened; "Wants a certified number" · votes |
| `data_requests` | added when `target_kind='data_request'` exists | its subject; "Data isn't in Agnes" · votes |
| `open_questions` | an undecided or reopened Open Knowledge Question | **rolled up**: one item per admin, "N open questions nobody has answered"; link `/admin/improvement/questions` |

Each per-item queue is one `_Queue` row in `src/repositories/admin_queue_items_pg.py` (SQL predicates, joining `metric_owners` and `users` live for "no live owner route"), one `SignalSpec` in `app/web/admin_signals.py` (zone *Needs you*, severity `action`), one card builder, and its outcome texts. **Rolled-up mode** is new. Today `_run_queue` rolls up only the items waiting at rollout (`admin_queue_backlog`), and anything that arrives later becomes its own item. A rolled-up queue has no `_Queue` row. It is an entry in `ROLLED_UP_QUEUES: dict[str, RolledUpQueue]`: a `count()` callable and a title. Source gaps count with `COUNT(*)` over open `source_gap` proposals. Open questions count with a new `memory_open_questions_repo().count_open(prompt_version)`, a `COUNT(*)` over the same grouping `groups()` uses, with no `LIMIT`; counting `groups()` rows would stop at its limit. There's no time throttle, because a rise held back by a quiet window would be lost once `last_count` moved past it. Re-arming only on growth already makes each item rare. It takes a separate branch in `_run_queue` on every run:
- its count is the whole current waiting set, with no rollout backlog and no `admin_queue_backlog` rows;
- it never calls `_sync_items`, so it has no per-item rows;
- it upserts one rolling item per admin with the `queue_event_key`, titled with its title, and re-arms only when N exceeds the queue's stored `last_count`;
- it stores the new N with `set_count`, which also records a drop, so the next rise re-arms;
- it closes the item with "Queue cleared" when N is 0, and closes it for anyone no longer an admin.
Per-item rows of the same queue cannot exist, so there's nothing to reconcile between the two modes.

**The badge counts waiting work, not Inbox items**, as it already does for a backlog roll-up: `notifications_inbox_pg.counts` weights a queue-level `admin_queue` row by its `admin_queue_backlog` rows. `counts` gains a `rolled_up_queues` argument, and a rolled-up queue's row weighs `GREATEST(1, admin_queue_notification_state.last_count)` for its key. Twelve source gaps count as twelve on the bell, behind one Inbox row.

The decide paths for these items get `@refreshes_admin_queue`: memory proposal decisions, source-gap promotion and dismissal, report resolution, certification-request resolution and filing, and finding submission.

## 4. Metric owners: one item per metric

A new job, `metric-owner-notifications`, runs on the same 5-minute schedule and the same queued-refresh pattern as the admin notifier, under its own lock. It only runs on Postgres with `metric_governance` on. With the switch off, it closes every open owner item with "Metric governance is off".

For each metric with an active, person owner, it counts what waits on that owner: open semantic findings whose `metric_id` is the metric, and open `issue` reports naming it (plus the #4215 reasons if R4 says yes). Then:

- **Something waits:** upsert one rolling Inbox item, kind `metric_owner`, `event_key` `metric_owner:<metric_id>`, `target_type` `metric`, `target_id` = the metric id. Title: "<metric name>: N things wait on you". Body: "1 proposed change · 2 reports of a wrong answer". URL: `/metric-catalog/<metric_id>`. It is re-armed (comes back as new) only when the count is higher than the last run's, so repeats and steady state stay quiet.
- **Nothing waits:** close the item as handled ("Nothing left", by whoever decided the last one).
- **Owner changed:** close the old owner's item ("You no longer own this metric"). The new owner gets their own on the same run.

**One helper for every per-person rolling item.** The owner job, and later unified memory's "Agnes remembered N things about you" (M14), call one function, `app/services/rolling_notify.py::announce_count(user_id, payload, count, *, resolution)`:

- With `count == 0`, it closes the item as handled.
- Otherwise it `upsert_rolling`s it, re-armed only when `count` exceeds the last count stored for `(user_id, event_key)`.

The last count lives in a new Postgres-only table, `rolling_notification_counts (user_id, event_key, last_count, updated_at)`, one Alembic revision in S2. The admin notifier keeps its own per-queue state.

The same helper is the seam for personal memory: unified memory's M14 item, "Agnes remembered N things about you" (Auto) or "wants to remember" (Ask), is `announce_count(uid, {event_key: "memory_remembered:<uid>", url: "/me/memories", ...}, n)`. That design and its undo/approve belong to the unified-memory plans (#4481, M9 #4314), not to this one.

`metric_owner` joins `NEEDS_YOU_KINDS`. On the bell, an `announce_count` row weighs its `rolling_notification_counts.last_count` (at least 1), joined on `(user_id, event_key)`, so an owner with three things waiting on one metric sees 3, the same rule as §3. The item is per person, so an admin who owns a metric gets the owner item and not an admin-queue item for the same finding (§1).

## 5. What the owner can do

**Decide a finding about their metric (R1).** The reviewer identity in `app/api/memory_review.py` / `src/corporate_memory/curation.py` gains `owned_metric_ids`, read while `metric_governance` is on. With it:

- `sees_proposal` admits a `semantic_model` proposal whose payload `metric_id` the reviewer owns **and** that is at organisation scope. A finding from a named agent's run stays on that agent's track until promoted (phase 2, M10+), so it never reaches an owner. Proposals carry no scope on `main` today, so the check is a missing scope (= organisation) until phase 2 adds one. The owner notifier counts only the findings this admits. What of its evidence they see follows R5: by default an evidence summary, not raw excerpts.
- `decide` lets that reviewer approve (with the one editable field, `new_text`) or reject it. Approval still goes through `decide_locked`, which writes the semantic annotation, so every check stays.
- `memory_reviewer_visible` is also true for a person who owns a metric with an open finding, so the existing proposal page opens for them. Listings show them only their own metrics' findings.
- Nothing else widens. Memory proposals, source gaps, promotion (#4426) and retargeting stay as they are.
- **An owner's decision is never automatic.** There is no policy or auto-approval path for owner routes; a person clicks. It is audited as the owner acting: the existing `semantic_finding.*` actions through `log_safe`, with `params.as = "metric_owner"` (admins `"admin"`), registered in `src/audit_events.py`.
- **One seam.** Owner scope is one function, `metric_owner_scope(user) -> frozenset[str]` in `src/corporate_memory/curation.py`, that `_Reviewer`, `sees_proposal` and `memory_reviewer_visible` call. Phase 2's reviewer scopes (M10+) replace that call with their scope, with no other change. The `decide` change in `review.py` is one branch, kept small because #4344 also touches the file; whichever lands second rebases.

**See and resolve reports on their metric.** The metric's page (`/metric-catalog/<metric_id>`) gets a **Waiting on you** section, shown to the owner and to admins when something waits. It lists open findings (each linking to its proposal page) and open reports (question, when, a Resolve action with a note). It is served by:

- `GET /api/metric-catalog/{metric_id}/waiting`: owner or admin; 404 for anyone else and when governance is off. Read posture `exempt` with reason; no MCP tool.
- `POST /api/semantic-feedback/{feedback_id}/resolution`: the owner of the report's metric, or an admin. It is the existing resolve logic, audited as `semantic_feedback.resolve`, and the CLI gets `agnes metrics reports resolve <id>`. The admin route keeps working unchanged.

The section is a new pattern slot on Padák's metric page; the #4215 comment tells him so.

## 6. Repeats and floods

| Risk | Guard |
|---|---|
| The same finding notifies twice | Stable `event_key` per item; the rolling upsert never re-toasts an unchanged item. |
| Fifty reports on one metric | One owner item per metric; the count grows in its text, and it is re-armed only when the count rises. |
| Hundreds of source gaps | One rolled-up item per admin for the whole queue. |
| A backlog on first rollout | The existing backlog roll-up: one "N from before the Inbox" item per queue. Owner items start from the current counts, so there is one item per metric with nothing per finding. |
| Many open findings on one metric | Not capped: `submit_finding` refuses a duplicate only for an open `replace_text` on the same address, and any number of `append_caveat` findings can be open. The bound is the owner item itself, which stays one per metric whatever the count, and the admin side, where a finding routed to an owner is not an admin item. |
| Notifications after the work is done | Both reconcilers mark items handled on the next run, and a decision queues a refresh within seconds. |

## 7. Language

`GLOSSARY.md` changes in the build PR, via `agnes-domain-language`:

- **Metric Owner**: add "decides semantic findings about the metric and resolves reports that an answer using it looked wrong".
- **Source Gap** (new, Memory): "A Memory Signal or Improvement Proposal saying that what is written down about some data is wrong, out of date or silent; it waits for an admin on the Source gaps tab, who promotes it or dismisses it. _Avoid_: data request (the data is there), knowledge gap."
- **Data Request**: defined by the producer's PR, with "goes to the admins" from this design. This PR does not add it as "(not built yet)", so the two PRs don't both write the entry.
- Inbox kinds reuse **Needs you**. No new user-facing noun.

## 8. Build slices

1. **S1: admin queues.** `source_gaps` and `open_questions` (rolled up), `semantic_findings`, `semantic_reports`, `certification_requests`; refresh hooks; card texts. No routing to owners yet, so S1 alone already closes "nobody is told" for admins.
2. **S2: owner route.** `rolling_notify.announce_count` and its table; `metric_id` on new findings, plus a one-off backfill for open ones; the owner exclusion in the S1 predicates; the `metric-owner-notifications` job; the reviewer `owned_metric_ids`; the Waiting on you section and its two endpoints; the CLI command; glossary, user docs (`app/user_docs/` metric governance and notifications pages), changelog fragment.
3. **S3: data requests.** One `_Queue` row and one card, once `target_kind='data_request'` is on `main`.

## 9. Tests (CLAUDE.md exceptions)

- **Basic coverage of the new feature**: one finding on an owned metric gives its owner one item, the owner decides it, and the item is handled; the same finding with governance off goes to admins.
- **Security**: an owner sees the evidence summary, not the excerpts (R5 default); a non-owner, non-admin gets 403/404 on the finding, its evidence, the waiting endpoint and resolution; an owner of metric A cannot decide a finding on metric B.
- **Non-obvious logic**: the re-arm-only-on-growth rule, and the rolled-up queue's count.

Everything else is verified by running it on a local Postgres instance: file findings, reports and certification requests, and watch the Inbox.
