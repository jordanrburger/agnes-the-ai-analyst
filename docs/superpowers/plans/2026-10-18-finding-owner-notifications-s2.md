# Finding owner notifications S2 (metric-owner route) Implementation Plan

**Goal:** A semantic finding or a wrong-answer report about a metric with an owner reaches that owner as one rolling Inbox item per metric, and the owner can decide the finding (org scope only, evidence summary only) and resolve the report. Admins keep everything.

**Spec:** `docs/superpowers/specs/2026-10-14-finding-owner-notifications-design.md` §1, §2, §4, §5, §8 S2, §9; rulings R5 and R7 (Jordan, 2026-10-17).

**Split:** S2a (this plan's backend, carries the migration) and S2b (the "Waiting on you" section on the metric page, web only, stacked).

## Departures from the spec, on purpose

- The owner pass runs inside the existing `admin-queue-notifications` job, after its queues, rather than as a separate `metric-owner-notifications` job. It gets the same five-minute schedule and the same refresh after every decision (`refreshes_admin_queue`) with no new job kind, scheduler entry or lock.
- `metric_id` on open findings is filled in by the owner pass (idempotent, only where missing) rather than by a one-off script, so findings filed before S2 and findings whose model was renamed get the same treatment.

## Tasks

1. **Table and repository.** Alembic `rolling_notification_counts (user_id FK users CASCADE, event_key, last_count, updated_at)`, PK `(user_id, event_key)`; `rolling_notification_counts_pg.py`, PG-only, through the factory.
2. **`app/services/rolling_notify.py::announce_count`.** 0 closes the item as handled; otherwise `upsert_rolling`, re-armed only when the count exceeds the stored one; stores the new count, a drop included.
3. **Owner routes (`src/semantic/metric_owner_routes.py`).** Governance switch; live owners (active person accounts); `owned_metric_ids(user)`; whether a finding is routed (org scope and a live-owned `metric_id`); the metric id of a finding's address via `projected_metric_ids`.
4. **`metric_id` on findings.** `submit_finding` records it; the owner pass backfills open findings that lack it.
5. **S1 exclusion.** `semantic_findings` and `semantic_reports` leave out what is routed to a live owner (governance on); the admin item closes with "Sent to the metric owner".
6. **Owner pass.** Per live owner × metric: counts of open org-scope findings and open `issue` reports; `announce_count` with kind `metric_owner`, event key `metric_owner:<metric_id>`; an item whose owner no longer owns the metric closes ("You no longer own this metric"); governance off closes every owner item ("Metric governance is off").
7. **Reviewer scope.** `metric_owner_scope(user)` in `curation.py`. Proposal list, detail and decide accept an owner for org-scope findings on their metrics; detail returns an evidence summary (counts, people, when, signal kinds), never excerpts, to a non-admin owner. `decide` takes `owned_metric_ids`; an owner decision is never automatic, and it is audited with `params.as = "metric_owner"`.
8. **Endpoints.** `GET /api/metric-catalog/{metric_id}/waiting` (owner or admin; 404 otherwise and with governance off) and `POST /api/semantic-feedback/{feedback_id}/resolution` (the report's metric owner, or an admin). CLI `agnes metrics reports resolve <id>`.
9. **Inbox.** `metric_owner` joins `NEEDS_YOU_KINDS`; the bell weighs an `announce_count` row by its stored count.
10. **Docs.** Glossary (Metric Owner, Source Gap), user docs, API reference, changelog.

## Tests (each names its exception in the PR body)

- Basic coverage: one finding on an owned metric gives the owner one item; the owner decides it and the item is handled; with governance off the finding stays with admins.
- Security (exception 2): a non-owner non-admin gets 403/404 on the finding, the waiting endpoint and resolution; the owner of metric A cannot decide a finding on metric B; an owner sees the evidence summary, not excerpts.
- Non-obvious logic (exception 3): re-arm only on growth.
