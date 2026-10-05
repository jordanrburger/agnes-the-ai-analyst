# Route-planning pilot register: 9 active items, 1 overdue, 1 without an owner

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/living-register@2`.*

Reader: Head of Dispatch. Owner: Dispatch Operations analyst. Status: current. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

9 active items, 1 closed, 1 merged. P-01, P-07 and P-09 are urgent; P-06 is overdue and stale; P-08 is unassigned. Initial baseline.

<!-- cs:guide -->
## How to use this register

**What belongs here:** risks, defects and decisions of the route-planning pilot at the North and Harbor depots. Events and meeting notes do not; they belong in the incident log.

**Identity:** each item has one ID, `P-` plus a number, never reused. One root cause is one item; a defect links to its finding ID (F-xx) in the findings report.

**Statuses:** Open, In progress, Awaiting decision, Blocked, Closed, Merged. Open moves to In progress or Awaiting decision, then to Closed. Open or In progress moves to Blocked when it waits on something outside its owner, and back when that clears. Any item may be Merged into another; the merged ID stays listed and names the ID it was merged into. A Closed item reopens only with new evidence, recorded in Changes.

**Maintenance:** the Dispatch Operations analyst updates the register every Monday. An item is stale when its last-verified date is more than 14 days old. Urgent means High priority with a status other than Closed or Merged.

<!-- cs:register -->
## Register

**Summary as of 6 Oct 2026.** Urgent: P-01, P-07, P-09. Overdue: P-06 (due 2 Oct). Stale: P-06 (last verified 14 Sep, 22 days ago). Unassigned: P-08. Takeaway: one item, P-06, is both overdue and stale, and it blocks the comparison in the data report. Text equivalent: this paragraph; the table repeats each flag in its columns.

| ID | Item | Status | Priority | Owner | Next action | Due | Last verified | Evidence |
|---|---|---|---|---|---|---|---|---|
| P-06 | Harbor's second loading bay (opened 7 Sep) may explain part of its gain | Open, overdue, stale | Medium | Depot manager, Harbor | Provide loading-bay throughput before and after 7 Sep | 2 Oct 2026, overdue; follow-up due 9 Oct 2026 | 14 Sep 2026 | E3 |
| P-01 | Stale plan shown as current when the traffic feed times out (F-01) | In progress | High | Planner platform owner | Ship stale banner and plan age | 16 Oct 2026 | 2 Oct 2026 | E2, E6 |
| P-09 | Traffic feed timeouts recur: three in six weeks | Open | High | Planner platform owner | Ask the vendor for a root cause | 20 Oct 2026 | 1 Oct 2026 | E2 |
| P-07 | Decision: extend, expand or stop the pilot | Awaiting decision | High | Head of Dispatch | Decide at the 16 Oct review | 16 Oct 2026 | 6 Oct 2026 | Strategy brief |
| P-03 | Window changes after 05:00 are not applied (F-03, inspection-only) | Open | Medium | Planner platform owner | Reproduce in staging | 13 Oct 2026 | 28 Sep 2026 | E2, E3 |
| P-05 | Pilot depots were picked for low scores, so part of the gain may be regression to the mean | Open | Medium | Data analyst | Fix the matched-depot rule before 2 Nov | 13 Oct 2026 | 5 Oct 2026 | Data report, frame |
| P-02 | Loaded parcel moves to another van on refresh (F-02) | In progress | Medium | Planner platform owner | Ship load pinning | 23 Oct 2026 | 2 Oct 2026 | E6 |
| P-04 | Fallback control is hard to find (F-04) | Open | Low | Planner platform owner; Dispatch training lead verifies | Move the control into the stale banner | 30 Oct 2026 | 2 Oct 2026 | E4 |
| P-08 | Four of 18 dispatchers did not answer the survey | Open | Low | Unassigned | Unassigned | Unassigned | 5 Oct 2026 | E4 |
| P-10 | Harbor scanners on outdated firmware misdated some scans | Closed 25 Sep 2026: firmware 4.2 installed on all Harbor scanners | Medium | Depot manager, Harbor | None | Not applicable | 28 Sep 2026 | Scan export of 28 Sep |
| P-11 | Console shows no plan age | Merged into P-01 on 29 Sep 2026 | High | Planner platform owner | None; see P-01 | Not applicable | 29 Sep 2026 | E2 |

<!-- cs:watch-points -->
## Watch points

- **December peak.** Trigger: the matched depots' weekly on-time rate moves more than 3 points. Action: rerun the comparison before reading any pilot result.
- **Vendor feed.** Trigger: more than one timeout a week. Action: raise P-09 with vendor management.
- **P-06.** Trigger: no throughput export by 9 Oct. Action: the Head of Dispatch asks the Harbor manager directly.

<!-- cs:changes -->
## Changes

Initial baseline, 6 Oct 2026. Eleven items entered: nine active, P-10 closed on 25 Sep, P-11 merged into P-01 on 29 Sep.

Open contradiction: 6 of 14 surveyed dispatchers reported difficulty finding the fallback, while depot managers reported none. Resolve P-04 through the timed walk-through. The +3.8-point unadjusted gain and the +1.5-point adjusted difference are compatible: they answer different questions (P-05).

<!-- cs:appendix -->
## Appendix

**History of P-01.**

| Date | Event |
|---|---|
| 12 Sep 2026 | First stale-plan episode, Harbor: 71 orders, 55 late |
| 28 Sep 2026 | Second episode, North: 80 orders, 58 late |
| 29 Sep 2026 | P-11 merged into P-01 |
| 1 Oct 2026 | Third episode, North: 61 orders, 50 late |
| 2 Oct 2026 | Reproduced in staging, five of five attempts |

**Evidence key.** E1: `delivery_events` export, 5 Oct 2026 06:00. E2: planner incident log. E3: Harbor depot notes, 7 Sep. E4: dispatcher survey, 14 of 18 responses. E6: staging test sheet, 2 Oct 2026.

Takeaway: the defect struck three times before it was reproduced, and the last two episodes touched 141 orders. Text equivalent: the table.
