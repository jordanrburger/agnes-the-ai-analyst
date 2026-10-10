# September supply review: two of five KPIs are off track; switch the supplier of part C and order part A

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/decision-report@1`.*

Reader: Head of Operations. Owner: Supply planning. Status: final. Updated 6 Oct 2026; data as of 5 Oct 2026 06:00.

In September 2026, part C lead time (9.4 days against 7) and part A stock cover (6.1 days against 7) are off track. Switch the supplier of part C and create a purchase order for part A; monitor fill rate (91.2% against 95%, at risk) and supplier on-time rate.

<!-- cs:actions -->
## Action list

Declared by Supply planning; this report recommends nothing outside it.

- **Create a purchase order:** order stock from the current supplier.
- **Switch supplier:** move a part to its approved alternate supplier.
- **Update the forecast:** change the demand forecast and rerun planning.
- **Monitor:** take no action; review at the next report.

<!-- cs:status -->
## Status against target

Rule: on track at or beyond target; at risk within 5% of target; off track beyond that. For lead time and forecast error lower is better, so on track at or below target.

| KPI | September 2026 | Target | Status |
|---|---|---|---|
| Fill rate | 91.2% | 95% | At risk |
| Part C lead time | 9.4 days | 7 days | Off track |
| Stock cover, part A | 6.1 days | 7 days | Off track |
| Forecast error | 8.3% | 10% | On track |
| Supplier on-time rate | 93.5% | 95% | At risk |

Takeaway: two KPIs are well off target and two are close behind. Text equivalent: the rows above; no colour is used.

<!-- cs:problems -->
## Problems and likely causes

**Fill rate, 91.2% against 95%.** Hypothesis: part A ran short for 4 days in the second week of September. Evidence: 71% of unfilled order lines in the month contain part A (E1). Confidence: moderate, because part A stock cover is also below target. The gap to target is 4.0%, so the status is at risk.

**Part C lead time, 9.4 days against 7.** Hypothesis: the current supplier's capacity is constrained. Evidence: its lead time rose in each of the last 3 months (7.8, 8.6, 9.4 days; E2) while its order volume stayed flat. Confidence: high.

**Stock cover, part A, 6.1 days against 7.** Hypothesis: demand grew faster than the forecast. Evidence: part A demand was 6% above forecast, but forecast error overall is 8.3%, inside target. Confidence: low.

**Supplier on-time rate, 93.5% against 95%.** Hypothesis: one late shipment on 19 Sep. Evidence: without it the rate is 94.8% (E2). Confidence: low.

<!-- cs:recommendations -->
## Recommended actions

| Problem | Action | Owner | Expected effect |
|---|---|---|---|
| Fill rate | Monitor | Supply planning | Driven by the part A shortage, resolved by the purchase order below; review in the October report |
| Part C lead time | Switch supplier for part C | Procurement lead | Lead time near the alternate supplier's 6.5 days from the second order |
| Stock cover, part A | Create a purchase order for part A | Buyer | Part A cover back to 7 days or more within 10 days; fill rate recovers by about 2 points |
| Supplier on-time rate | Monitor | Supply planning | One late shipment is not a trend; review in the October report |

<!-- cs:provenance -->
## Data and verification

Sources, all inspected on 5 Oct 2026: E1, the `order_lines` export (as of 5 Oct 06:00); E2, the `supplier_deliveries` export (same time).

Verified: fill rate, lead time and supplier on-time rate, recomputed from the approved metric definitions. Unverified: forecast error, taken from the planning tool without a certified query. Data age: about 1 day.
