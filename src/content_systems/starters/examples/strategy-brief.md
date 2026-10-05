# Extend the route-planning pilot for eight weeks before any expansion

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/strategy-brief@2`.*

Reader: Head of Dispatch, who decides. Owner: Dispatch Operations. Status: for decision. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Extend the pilot at North and Harbor for eight weeks from 2 Nov, with the stale-plan defect fixed, rather than expanding to all nine depots or stopping. Decide by 16 Oct.

<!-- cs:question -->
## The question

Should Copper Finch Meals expand hourly re-planning to all nine depots, extend the pilot at North and Harbor, or stop it? The Head of Dispatch decides at the review on 16 Oct 2026.

<!-- cs:recommendation -->
## Recommendation

Extend. The bet: eight more weeks with F-01 and F-02 fixed will show whether the +1.5 point gain is real. Expected outcome: an expansion decision by 11 Jan 2027; the result may remain inconclusive. Resources: about 5 person-weeks of engineering and one week of dispatcher training. Opportunity cost: customer delivery estimates move from Q4 to Q1. Reversible in 5 minutes per depot. Not funded: the other seven depots. Reconsider on 11 Jan 2027, or at week 4 if the adjusted difference is at or below zero.

<!-- cs:decisions -->
## Decisions

**SB-D1.** Do we approve the extension and 5 person-weeks? Recommended: yes. Owner: Head of Dispatch. By 16 Oct.

**SB-D2.** Do we move delivery-estimate work to Q1? Recommended: yes. Owner: Head of Product. By 16 Oct.

<!-- cs:evidence -->
## What we know

**Known.** Pilot depots rose from 86.5% to 90.3% on time; matched depots rose 2.3 points, leaving +1.5 points (E1, verified, 5 Oct). The day-clustered 95% interval is -0.9 to +3.9, so zero is plausible (verified). Three stale-plan episodes touched 212 orders, 163 late; excluding them gives +2.1 points (E2; the arithmetic is verified, the counterfactual is not). Findings F-01 and F-02 are reproduced; F-03 is inspection-only (findings report).

**Assumed.** A guarded planner delivers about +2 points. The pilot's gain transfers to depots with a better baseline. Both are assumptions.

**Unknown.** Behaviour in the December peak. How much of Harbor's gain comes from its new loading bay (P-06, overdue). Whether the vendor's traffic feed times out more often under load.

**Scale assumption, unverified.** Extrapolating pilot volume gives roughly 17,000 orders a week across nine depots. At that volume each percentage point is about 170 fewer late orders a week; actual fleet volume and transferability are unverified.

<!-- cs:options -->
## Options

Criteria, in order: expected outcome, cost, time to evidence, risk, reversibility. No weighted score is used.

| Criterion | 1. No change (stop, static plans) | 2. Extend 8 weeks at two depots | 3. Expand to nine depots now |
|---|---|---|---|
| Expected outcome | Future late rate unknown; 11.1% was the company-wide baseline, not a forecast | Verdict on a +1.5 to +2 point gain | Up to about 255 fewer late orders a week, if the gain is real, transfers and volume is as assumed |
| Cost | None | 4 to 6 person-weeks, plus 1 week training | 10 to 14 person-weeks, unverified |
| Time to evidence | Immediate | 11 Jan 2027 | Mid-Feb 2027, without a comparison group |
| Main risk | Gain forgone | Peak season distorts the result | About 13 stale episodes per six weeks if the defect rate scales (inferred) |
| Reversibility | Not applicable | 5 minutes per depot | A depot at a time, but nine dispatch teams retrained |

Takeaway: option 2 is the cheapest way to turn an uncertain gain into a decision; option 3 buys speed at the price of no comparison group.

<!-- cs:next-steps -->
## Next steps

| Step | Owner | Due | Done when |
|---|---|---|---|
| Ship the stale banner (F-01) | Planner platform owner | 16 Oct 2026 | 10 of 10 forced timeouts raise it |
| Fix the matched-depot rule | Data analyst | 13 Oct 2026 | Rule recorded in the register (P-05) |
| Shadow week, then live at both depots | Head of Dispatch | 2 Nov 2026 | Acceptance tests pass |
| Week-4 interval check | Data analyst | 30 Nov 2026 | Check published |
| Review of the extension | Head of Dispatch | 11 Jan 2027 | Decision recorded |

<!-- cs:appendix -->
## Appendix

**Late orders avoided per week, by true effect, inferred.** Takeaway: even the optimistic case at two depots is small, 75 orders a week; the value of the decision lies in what it unlocks for nine depots. Text equivalent: the table.

| True effect, points | Two depots (about 3,800 orders a week) | Nine depots (about 17,000 orders a week) |
|---|---|---|
| 0 | 0 | 0 |
| +1.0 | 38 | 170 |
| +1.5 | 57 | 255 |
| +2.0 | 75 | 340 |

Source: weekly order counts from E1, pilot depots 22,610 orders over six weeks; nine-depot figure scaled from the average depot and unverified.
