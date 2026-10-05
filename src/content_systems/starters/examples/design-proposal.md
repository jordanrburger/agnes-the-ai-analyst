# Guarded hourly re-planning for dispatch: how it works, migrates and rolls back

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/design-proposal@2`.*

Reader: Head of Dispatch and the planner platform owner. Owner: Dispatch Operations. Status: for decision. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Approve building guarded hourly re-planning (a staleness alert, pinned loaded parcels and a one-click fallback) for North and Harbor by 23 Oct, and settle two open choices by 16 Oct.

<!-- cs:problem -->
## Problem

On-time delivery fell company-wide from 92.0% in Q2 to 88.9% between 13 Jul and 23 Aug (E1). A six-week pilot of hourly re-planning in North and Harbor gained about 1.5 points over matched depots, a result not yet distinguishable from chance (see the data report on the pilot). The pilot also exposed three defects that cost customers meals: on 12 Sep, 28 Sep and 1 Oct the planner served a stale plan, affecting 212 orders, 163 of them late (E2). A further 17 orders had a loaded parcel moved to a different van (E6). Customers receive cold or late meals; dispatchers repair plans by phone; depot managers carry the complaints.

<!-- cs:current-state -->
## How it works today

Two modes run side by side (E5, planner 0.9.3).

**Static mode (seven depots, and the pilot depots before 24 Aug).** A job at 05:00 builds one plan for the day. Dispatchers edit it by hand.

**Pilot mode (North, Harbor).** The planner rebuilds routes every hour from the live traffic feed. If the feed does not answer within 60 seconds, the planner keeps the previous plan and the console still shows "Plan current" (verified in staging, E6, five of five attempts). The planner treats a parcel as movable until the van departs, even after it has been scanned as loaded (reproduced four of five times, E6).

Not accessible: the vendor's planner source code. Behaviour above is from configuration, logs and staging runs, and is labelled inferred where it rests on logs alone.

<!-- cs:success -->
## Outcomes and boundaries

Acceptance thresholds, measured over eight live weeks:

- On-time delivery in the pilot depots exceeds the matched depots by at least 2.0 points, with a day-clustered 95% interval above zero.
- No stale plan stays unflagged for more than 20 minutes.
- No loaded parcel changes van without a dispatcher's action.
- At least 9 of 10 dispatchers switch to the fallback within two minutes in a timed walk-through.

Constraints: no change to the driver app or the vendor interface; no added headcount. Non-goals: the other seven depots, route-cost optimisation, customer delivery estimates.

<!-- cs:alternatives -->
## Alternatives

| Criterion | A. No change (static 05:00 plan) | B. Pilot as built (unguarded hourly) | C. Proposal (guarded hourly) |
|---|---|---|---|
| Expected on-time effect | None | About +1.5 points, uncertain | About +2 points, inferred from the pilot without stale episodes |
| Failure exposure | Plan cannot adapt to traffic | Three stale episodes in six weeks, 163 late orders | Stale plan flagged within 20 minutes |
| Cost | None | None to build; ongoing late-order cost | About 5 person-weeks, unverified estimate, plus 1 week of training |
| Time to evidence | Not applicable | Already measured | 8 live weeks from 2 Nov |
| Reversibility | Not applicable | Setting change | Setting change, 5 minutes per depot |

Option C wins because it keeps the benefit of B while bounding its measured failures; A forgoes the gain. If the 8-week result stays within the noise, A becomes the better option.

<!-- cs:proposal -->
## Proposal

Three changes, one walk-through. Case: Harbor, Tuesday, hourly refresh at 11:00.

**Before (pilot mode).** The 10:00 plan is current. At 11:00 the traffic feed times out. The planner keeps the 10:00 plan; the console says "Plan current". Dispatchers send vans on routes that ignore a road closure, as on 12 Sep, when the plan stayed stale for 2 h 40 min.

**After.**

1. **Staleness alert.** Each plan carries its creation time. At 11:20, 20 minutes after the refresh should have finished, the console shows a banner reading "Plan stale since 11:00" with a sound and the words "Use static plan". It never relies on colour alone.
2. **Fallback.** One click on "Use static plan" restores the 05:00 plan with the day's manual edits and asks for confirmation. Dispatcher acts at 11:21; the van routes are valid again by 11:22.
3. **Load pinning.** From the moment a parcel is scanned as loaded, a refresh may reorder that van's stops but cannot move the parcel to another van unless the dispatcher unpins it.

**Failure paths.** (a) The feed returns at 11:30: the planner does not resume by itself; the dispatcher re-enables hourly mode. (b) Nobody acknowledges the banner within 10 minutes: it escalates to the shift lead. (c) The static plan is missing because the 05:00 job failed: the console shows the last manual plan and the runbook for planner failure applies; platform on-call is called. (d) A pinned parcel blocks a better route: the dispatcher unpins it, and the unpin is logged.

<!-- cs:delivery -->
## Delivery

| Phase | Dates | Owner | Exit test |
|---|---|---|---|
| Build: alert and fallback, then pinning | 7 to 23 Oct | Planner platform owner | AT-1, AT-2 pass in staging |
| Shadow week at North and Harbor, no dispatcher action | 26 Oct to 1 Nov | Head of Dispatch | Alert latency under 20 minutes in every forced timeout |
| Live at North and Harbor | 2 Nov to 27 Dec | Head of Dispatch | Acceptance thresholds above |

Migration: a per-depot setting switches between static and hourly mode; no data moves. Compatibility: the 05:00 job stays as the fallback source, so it cannot be retired. Acceptance tests: AT-1, forced feed timeout raises the banner within 20 minutes in 10 of 10 runs; AT-2, 20 forced refreshes move no loaded parcel; AT-3, the timed fallback walk-through above.

Monitoring: plan age, banner count, double assignments, and weekly on-time against the matched depots. Rollback triggers, any one of which reverts the depot to static mode: an unflagged stale plan older than 20 minutes; a loaded parcel moved without an unpin; pilot-depot on-time more than 1 point below the matched depots for five days in a row.

<!-- cs:challenge -->
## What could invalidate this

- **The gain is zero.** Signal: at week 4 the lower bound of the day-clustered interval is still below -1.0 point; stop and choose A.
- **Feed timeouts become frequent.** Three in six weeks is tolerable. Signal: more than one a week; the alert then fires too often to trust.
- **Dispatchers ignore the banner.** Signal: median acknowledgement above 5 minutes in the shadow week (E4 suggests 6 of 14 could not find the fallback unaided).
- **Pinning costs efficiency.** Signal: route kilometres rise more than 3% against pilot weeks.
- **December peak distorts the 8 weeks.** Signal: the matched depots move more than 3 points week to week.

<!-- cs:decisions -->
## Decisions

**D-1. Do we build guarded re-planning for North and Harbor?** Recommended: yes. Owner: Head of Dispatch. Deadline: 16 Oct 2026. Cost of delay: each week of delay pushes the eight live weeks further into the December peak.

**D-2. Is the staleness threshold 20 or 30 minutes?** Recommended: 20, because the 12 Sep episode lasted 2 h 40 min and 30 minutes would still expose about 15% more orders on the three known episodes (inferred). Owner: Planner platform owner, with the Head of Dispatch consulted. Deadline: 9 Oct 2026. Cost of delay: it blocks the alert build.

<!-- cs:evidence -->
## Evidence

- **E1** `delivery_events` export, as of 5 Oct 2026 06:00: on-time rates. Verified.
- **E2** Planner incident log, entries of 12 Sep, 28 Sep and 1 Oct: stale-plan episodes and affected orders. Verified.
- **E4** Dispatcher survey, 14 of 18 responses: fallback discoverability. Verified; four dispatchers did not answer.
- **E5** Planner configuration at version 0.9.3, section "refresh" and "fallback". Verified.
- **E6** Staging reproduction run of 2 Oct 2026, test sheet rows 1 to 10: timeout and double assignment. Verified.
- **Unverified:** the 5 person-week estimate, and the effect of pinning on route length.

<!-- cs:appendix -->
## Appendix

Estimate breakdown, by the planner platform owner, 4 Oct 2026, unverified.

| Work | Person-weeks |
|---|---|
| Staleness alert and escalation | 1.5 |
| Load pinning and unpin log | 2 |
| Fallback confirmation text and switch | 0.5 |
| Shadow-week tooling | 1 |
| **Total** | **5** |

Takeaway: pinning is the largest piece, so a slip there is the main schedule risk to the 23 Oct build date.
