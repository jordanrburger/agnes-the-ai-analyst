# Route-planning pilot: on-time delivery rose 3.8 points, 1.5 beyond matched depots, but not yet distinguishable from chance

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/data-report@2`.*

Reader: Head of Dispatch. Owner: Analytics. Status: final. Updated 6 Oct 2026; data as of 5 Oct 2026 06:00.

During 24 Aug to 4 Oct 2026, pilot-depot on-time delivery rose from 86.5% to 90.3%, versus a 2.3-point improvement at comparison depots. Adjusted difference: +1.5 points (day-clustered 95% interval -0.9 to +3.9, includes zero).

<!-- cs:frame -->
## Analysis frame

- **Question:** did on-time delivery in the pilot depots (North, Harbor) change during the six-week pilot, and does the change survive comparison with similar depots?
- **Population:** delivered orders in North and Harbor (pilot) and in Mill and Ridge (comparison: the other two of the four lowest-performing depots). Excluded: orders cancelled before dispatch and customer-requested reschedules (3.1% of orders).
- **Period:** baseline Mon 13 Jul to Sun 23 Aug 2026; pilot Mon 24 Aug to Sun 4 Oct 2026. All times are in the depots' shared local timezone, Europe/London.
- **Grain and denominator:** one delivered order; the denominator is delivered orders in scope. On time means delivered from the start to the end of the promised two-hour window; early and late deliveries both count as not on time.
- **Baseline:** each depot's own six weeks before the pilot.

<!-- cs:results -->
## Results

**Finding 1: every depot improved, the pilot depots most.** Verified: recomputed on 5 Oct from E1.

| Depot | Baseline on-time (orders) | Pilot on-time (orders) | Change, points |
|---|---|---|---|
| North (pilot) | 85.8% (11,020) | 91.4% (11,380) | +5.6 |
| Harbor (pilot) | 87.2% (10,820) | 89.2% (11,230) | +2.0 |
| **Pilot total** | **86.5% (21,840)** | **90.3% (22,610)** | **+3.8** |
| Mill (comparison) | 86.5% (10,400) | 88.9% (10,610) | +2.4 |
| Ridge (comparison) | 87.3% (10,550) | 89.5% (10,770) | +2.2 |
| **Comparison total** | **86.9% (20,950)** | **89.2% (21,380)** | **+2.3** |

Table 1. Takeaway: all four depots improved, and the pilot depots improved about 1.5 points more. Text equivalent: the rows above; no colour is used.

**Finding 2: the adjusted difference is +1.5 points, with a wide interval.** The pilot depots' late rate fell from 13.5% to 9.7% (28% relative); the comparison depots' fell from 13.1% to 10.8% (18% relative). The difference between the two changes is +1.5 points. The order-level 95% interval is +0.6 to +2.4. The interval that respects day-to-day clustering (bootstrap over delivery days, 2,000 resamples) is -0.9 to +3.9, so zero is plausible. Confidence: low to moderate, because the sturdier interval spans zero.

**Finding 3: three stale-plan episodes cost the pilot depots part of its gain.** On 12 Sep, 28 Sep and 1 Oct the planner served an outdated plan: 212 orders, 163 of them late (E2). Without those orders the pilot depots reach 90.9% on time (+4.4 points), and the difference against the comparison depots becomes +2.1 points. Inferred: the episodes are a defect, not the idea.

**Finding 4: the depots did not move together.** North gained 5.6 points; Harbor gained 2.0, below the comparison depots' 2.3. Harbor opened a second loading bay on 7 Sep (E3), which also affects its result.

<!-- cs:interpretation -->
## Interpretation

This section is interpretation, not result.

Four explanations compete. The pilot may have helped: hourly re-planning matches the pattern, since North gained most and its dispatchers used the re-plan most (E4). Regression to the mean is possible, since the pilot depots were picked for low scores; Mill and Ridge were picked the same way, which helps but does not prove the effect is equal in both groups. The comparison adjusts for changes shared by both groups; it does not establish that seasonality (the return of school terms in September) or regression to the mean affected them equally. Harbor's new loading bay is not adjusted for and may explain part of its gain.

The data favour a small positive effect of about 1.5 to 2 points. They do not exclude zero, and the depots were not assigned at random, so this is association with a plausible mechanism, not proven cause. What would settle it: eight more weeks with the stale-plan defect fixed and the comparison rule fixed in advance.

<!-- cs:limitations -->
## Limitations

- **Four depots, six weeks.** The sturdier interval is wide because the day-level sample is small. Effect on the conclusion: the sign is uncertain.
- **No random assignment.** Pilot depots were chosen for low scores. Effect: the comparison may not be fully comparable. The six baseline weeks show similar slopes (pilot +0.1, comparison +0.2 points a week; inferred from E1).
- **Scanner timestamps.** Harbor scanners ran outdated firmware until 25 Sep; the share of misdated deliveries is unverified. Effect: Harbor's baseline may be slightly pessimistic.
- **Survey coverage.** 14 of 18 dispatchers answered E4; the four who did not are unknown.

<!-- cs:method -->
## Method

Sources, all inspected on 5 Oct 2026: E1, the `delivery_events` export (as of 5 Oct 06:00; columns `order_id` for deduplication, `depot_id` for grouping, `delivery_date` for day clustering, `promised_window_start`, `promised_window_end`, `delivered_at`, and `status` plus `reschedule_requested` for the exclusions); E2, the planner incident log (entries of 12 Sep, 28 Sep, 1 Oct); E3, depot notes from Harbor (entry of 7 Sep); E4, the dispatcher survey (14 of 18 responses).

An order is on time when `delivered_at` falls from `promised_window_start` to `promised_window_end`. The change per group is pilot minus baseline; the adjusted difference is the pilot group's change minus the comparison group's change. The day-clustered interval resamples whole delivery days, each with its orders, 2,000 times.

Checks: order counts agree with the operations dashboard within 0.1%; 41 duplicate order records were removed before counting; no late-arriving events after 5 Oct 06:00 are included.

<!-- cs:actions -->
## Actions

| Action | Owner | Due | Done when |
|---|---|---|---|
| Confirm Harbor loading-bay throughput before and after 7 Sep | Depot manager, Harbor | 9 Oct 2026 | Throughput export attached to this report |
| Rerun this analysis after eight more weeks with the stale-plan defect fixed | Data analyst | 11 Jan 2027 | Version 2 of this report published |
| Fix the comparison rule (depots, period, metric) in advance | Data analyst | 13 Oct 2026 | Rule recorded in the register (P-05) |

<!-- cs:appendix -->
## Appendix

**Weekly on-time rates.** Pilot depots exceeded comparison depots by 0.7 to 1.6 points each week. These are contemporaneous gaps, not baseline-adjusted effects. Text equivalent: the table; no colour is used.

| Pilot week | Pilot depots | Comparison depots | Gap, points |
|---|---|---|---|
| 1 (from 24 Aug) | 88.9% | 88.1% | +0.8 |
| 2 | 89.6% | 88.7% | +0.9 |
| 3 | 90.9% | 89.5% | +1.4 |
| 4 | 91.2% | 89.6% | +1.6 |
| 5 | 90.1% | 89.4% | +0.7 |
| 6 (to 4 Oct) | 91.1% | 89.9% | +1.2 |

The weekly gaps average 1.1 points. The 1.5 headline is larger because the pilot depots started 0.4 points below the comparison depots (86.5% against 86.9%), and the headline adjusts for that.

Definitions: on time, delivered inside the promised two-hour window; late rate, one minus the on-time rate; comparison depot, a depot in the lowest four by baseline on-time that did not take part in the pilot.
