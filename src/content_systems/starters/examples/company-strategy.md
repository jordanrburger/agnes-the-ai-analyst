# Copper Finch Meals strategy 2027 to 2028: win on the delivery window in nine depots before opening new cities

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/company-strategy@1`.*

Reader: the leadership team and depot managers. Owner: Chief Operating Officer. Status: for adoption. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Through December 2028 we win by delivering the meal inside the promised two-hour window, and we open no new city until company-wide on-time delivery reaches 94%. Today it is 88.9%.

<!-- cs:direction -->
## Direction

Copper Finch Meals will be the meal-kit company a customer can plan an evening around. Over the next 27 months every pound, engineer and depot manager's hour goes first to getting the right box to the right door inside its window, and only then to growth. When two priorities collide, the one that moves on-time delivery wins.

<!-- cs:situation -->
## Where we stand

- **Reliability slipped.** On-time delivery fell from 92.0% in Q2 to 88.9% between 13 Jul and 23 Aug 2026, across nine depots and roughly 17,000 orders a week (delivery export E1, 5 Oct; the weekly volume is scaled from the pilot depots and unverified).
- **Late meals cost customers.** Late orders drive the largest share of support contacts, according to the support lead's quarterly review (E7, Q3 2026; verified, not re-computed here).
- **A fix exists but is unproven.** Hourly re-planning at North and Harbor gained 1.5 points over matched depots; the 95% interval is -0.9 to +3.9, so zero is plausible (data report on the pilot, verified). Three stale-plan episodes touched 212 orders (F-01).
- **Unknown.** Whether the gain holds in the December peak, and how much of Harbor's result comes from its new loading bay (P-06).

Forecasts below are labelled. Everything else is inspected.

<!-- cs:choices -->
## Strategic choices

**Where we compete: the delivery window, not the range.** We keep today's menu size and invest in the promise customers notice most. Alternative rejected: widening the menu to 40 recipes, which the product team estimates lifts retention but adds picking errors at every depot (unverified).

**How we win: plan every route live, and tell the dispatcher when the plan cannot be trusted.** Guarded hourly re-planning (staleness alert, pinned loaded parcels, one-click fallback) goes to every depot, in stages, after the eight-week extension at North and Harbor proves the gain.

**What we decline.**

- **No new cities before 94% on-time.** Opening a city adds depots we cannot yet run reliably. Cost: about two quarters of forgone sign-ups.
- **No price promotions as a retention tool.** Discounts buy a customer once; a late box loses them again.
- **No rebuild of the planner.** We guard the vendor planner rather than replace it; a replacement would delay the window gains by about a year (inferred).

<!-- cs:capabilities -->
## Capabilities we need

| Capability | Today | Required | Gap |
|---|---|---|---|
| Know when a plan is stale | Console shows "Plan current" after a feed timeout | Banner within 20 minutes | Build (F-01) |
| Hold a loaded parcel on its van | Parcel can move on refresh | No move without a dispatcher's action | Build (F-02) |
| Measure an effect against comparable depots | One ad hoc comparison | A frozen matched-depot rule | Define (P-05) |
| Run two depots with hourly planning | Two depots | Nine depots | Training and shadow weeks |

<!-- cs:allocation -->
## Where the resources go

Shares of the 2027 engineering and operations effort, set by the Chief Operating Officer; the Head of Dispatch and Head of Product settle trade-offs between them.

| Initiative | Share | Note |
|---|---|---|
| Guarded re-planning, all depots | 45% | Gated by the eight-week extension result |
| Depot reliability (scanners, loading bays) | 25% | Includes P-06 follow-up |
| Customer delivery estimates | 15% | Moved to Q1 2027 |
| New-city groundwork | 0% | Declined until 94% |
| Everything else | 15% | Menu, billing, support tooling |

Deliberately underfunded: menu growth and the customer app redesign. A mid-year reallocation needs the leadership team's agreement in writing.

<!-- cs:execution -->
## How we execute

| Commitment | Owner | Due | Done when |
|---|---|---|---|
| Extend the pilot at North and Harbor for eight weeks | Head of Dispatch | 2 Nov 2026 | Live with acceptance tests AT-1 to AT-3 passed |
| Decide expansion to all depots | Chief Operating Officer | 11 Jan 2027 | Decision recorded with the adjusted result |
| Install the matched-depot rule | Data analyst | 13 Oct 2026 | Rule recorded in register item P-05 |
| Publish the quarterly reliability review | Dispatch Operations | 15 Jan 2027 | Review sent to the leadership team |

The leadership team meets on the first Monday of each month and reviews only the measures below.

<!-- cs:measures -->
## How we measure

| Measure | Baseline | Target | Guardrail | Owner |
|---|---|---|---|---|
| On-time delivery, all depots | 88.9% (13 Jul to 23 Aug 2026) | 94.0% by 31 Dec 2027 | Cost per order no more than 3% above Q2 2026 | Head of Dispatch |
| Pilot depots versus matched depots | +1.5 points (adjusted) | At least +2.0 points, interval above zero, by 27 Dec 2026 | No unflagged stale plan older than 20 minutes | Data analyst |
| Late-order support contacts | Q3 2026 level, per E7 | Down by one third by 31 Dec 2027 | Support response time unchanged | Head of Support |

Source: the `delivery_events` export for on-time rates; the support lead's review for contacts. Targets are commitments, not forecasts.

<!-- cs:review -->
## How we review

**Assumption: the pilot gain transfers to depots with a better baseline.** Failure signal: at week 4 of the extension the point estimate of the adjusted difference is at or below zero. Action: stop expansion and choose static plans for the other seven depots.

**Assumption: feed timeouts stay rare.** Failure signal: more than one a week. Action: raise register item P-09 with the vendor and pause staged rollout.

**Assumption: the December peak does not change the ranking of depots.** Failure signal: matched depots move more than 3 points week to week. Action: rerun the comparison before reading any result.

Scheduled reviews: 11 Jan 2027, then each quarter. The direction is reopened if on-time delivery is below 90.0% on 30 Jun 2027 despite full rollout.

<!-- cs:appendix -->
## Appendix

**Evidence list.** E1 `delivery_events` export, 5 Oct 2026 06:00. E7 support review, Q3 2026. Findings F-01 and F-02 and the data report on the pilot are the findings report and data report of 6 Oct 2026.

**What each point of on-time delivery is worth, inferred.** Takeaway: at nine depots each point is about 170 fewer late orders a week, so the 5.1-point gap to target is roughly 870 orders a week. Text equivalent: the table.

| On-time rate | Late orders a week (about 17,000 orders) |
|---|---|
| 88.9% | 1,887 |
| 91.0% | 1,530 |
| 94.0% | 1,020 |
