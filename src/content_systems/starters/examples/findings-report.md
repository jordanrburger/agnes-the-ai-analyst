# Planner 0.9.3 pilot review: not ready to expand, one high-severity stale-plan defect

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/findings-report@2`.*

Reader: Head of Dispatch. Owner: Quality Review. Status: final. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Not ready to expand: four findings (1 high, 2 medium, 1 low). Fix F-01 and F-02 before extending the pilot; F-03 and F-04 are inspection-only.

<!-- cs:scope -->
## Scope

**Examined:** route planner 0.9.3 in hourly mode, as run in the North and Harbor pilot depots, on a staging copy of the pilot configuration (console build 2.8). Reviewed 24 Sep to 5 Oct 2026.

**Criteria:** the right parcel on the right van inside the right window, and an operator who is told when the plan cannot be trusted.

**Method:** staging runs on 2 Oct (E6), review of the planner incident log (E2) and depot notes (E3), the delivery export (E1) and the dispatcher survey (E4).

**Excluded:** the driver app, the traffic vendor's internals, the seven static-mode depots, and any security review.

<!-- cs:coverage -->
## Coverage

24 planned checks: 15 passed, 2 failed, 2 blocked, 5 untested by execution.

| Area | Checks | Passed | Failed | Blocked | Untested |
|---|---|---|---|---|---|
| Staleness and refresh | 6 | 3 | 1 | 2 | 0 |
| Load pinning | 5 | 3 | 1 | 0 | 1 |
| Delivery windows | 4 | 3 | 0 | 0 | 1 |
| Fallback and console | 5 | 4 | 0 | 0 | 1 |
| Capacity and restart | 4 | 2 | 0 | 0 | 2 |
| **Total** | **24** | **15** | **2** | **2** | **5** |

Takeaway: the two failed checks sit in staleness and pinning; the gaps sit in feed latency, one pinning check, delivery windows, the timed fallback test and capacity and restart. Text equivalent: the table above.

Effect on the verdict: two feed-latency checks were blocked because the vendor sandbox was unavailable, and capacity at 5,000 orders an hour and restart during a refresh were not run. The report makes no statement about those areas; an area without a finding is not an area shown to be safe.

<!-- cs:findings -->
## Findings

Severity scale: **High**, customers receive late or wrong orders and no operator is warned; **Medium**, wrong orders in limited volume or a workaround is needed; **Low**, slows recovery only.

| ID | Severity | Confidence | Area | Status |
|---|---|---|---|---|
| F-01 | High | High | Staleness | Reproduced |
| F-02 | Medium | Medium | Load pinning | Reproduced |
| F-03 | Medium | Low | Delivery windows | Inspection-only |
| F-04 | Low | Medium | Fallback console | Inspection-only |

### F-01 Stale plan is shown as current when the traffic feed times out

- **Severity:** High, because late meals reach customers and nobody is told. **Confidence:** high; reproduced five of five times and matched to three production episodes.
- **Location:** refresh job and the console "Plan status" panel, planner 0.9.3.
- **Preconditions:** hourly mode on; the traffic feed does not answer within 60 seconds.
- **Expected:** the console marks the plan stale. **Actual:** the previous plan stays in force and the console reads "Plan current".
- **Evidence:** E6 rows 1 to 5 (2 Oct); E2 entries of 12 Sep, 28 Sep and 1 Oct. Verified.
- **Reproduction:** in staging, make the feed drop connections, trigger a refresh, read the console after 61 seconds.
- **Impact:** 212 orders in three episodes, 163 late.
- **Fix:** show plan age; raise a banner when a plan is more than 20 minutes older than it should be.
- **Verification:** a forced timeout raises the banner within 20 minutes in 10 of 10 runs.

### F-02 A loaded parcel moves to another van on refresh

- **Severity:** Medium, because volume is small but parcels are handled twice. **Confidence:** medium; reproduced four of five times, and the production link is inferred from scan logs.
- **Location:** assignment step of the refresh, planner 0.9.3.
- **Preconditions:** a driver is added after loading starts and a refresh runs.
- **Expected:** the parcel stays on its van. **Actual:** the parcel is reassigned and two vans show it.
- **Evidence:** E6 rows 6 to 10; E1 scan events for 17 orders. Verified in staging, inferred in production.
- **Reproduction:** in staging, start loading, add a driver, trigger a refresh, compare the van lists.
- **Impact:** 17 orders, 9 late.
- **Fix:** pin a parcel to its van from the loaded scan onward.
- **Verification:** 20 forced refreshes move no loaded parcel.

### F-03 Customer window changes made after 05:00 are not applied

- **Severity:** Medium, because the customer's own request is ignored. **Confidence:** low; not reproduced.
- **Location:** window input of the refresh. **Preconditions:** a customer changes the delivery window after 05:00.
- **Expected:** the next refresh uses the new window. **Actual:** the planner log shows the 05:00 window snapshot being used (inferred).
- **Evidence:** log review of E2 and E3: 38 pilot orders delivered outside an amended window. Inspection-only.
- **Reproduction:** none yet; the staging check is untested (Coverage).
- **Impact:** 38 orders, at most; some may have been late for other reasons.
- **Fix:** read live windows at each refresh.
- **Verification:** reproduce first in staging, then confirm the next refresh uses the new window.

### F-04 The fallback control is hard to find

- **Severity:** Low, because it slows recovery rather than causing the failure. **Confidence:** medium that discoverability is a problem, based on six survey responses and console inspection; recovery delay has not been measured.
- **Location:** console menu "Plan options", labelled "Use static plan", with no confirmation text.
- **Preconditions:** a dispatcher needs the fallback during a stale plan.
- **Expected:** the control is visible where the problem shows. **Actual:** 6 of 14 surveyed dispatchers could not find it unaided (E4).
- **Evidence:** E4 survey; console inspection on 3 Oct.
- **Inspection basis:** the console menu path and label were read on 3 Oct, and the survey responses were counted. A timed recovery test has not been run (see Coverage).
- **Impact:** minutes added to recovery during a stale plan.
- **Fix:** offer the control inside the stale banner from F-01.
- **Verification:** 9 of 10 dispatchers reach the fallback within two minutes in a timed walk-through.

<!-- cs:next-steps -->
## Next steps

| Finding | Action | Owner | Due | Closed when |
|---|---|---|---|---|
| F-01 | Ship the stale banner and plan age | Planner platform owner | 16 Oct 2026 | 10 of 10 forced timeouts raise the banner |
| F-02 | Ship load pinning | Planner platform owner | 23 Oct 2026 | 20 forced refreshes move no loaded parcel |
| F-03 | Reproduce in staging, then fix | Planner platform owner | 13 Oct 2026 | Reproduction recorded, then fix verified |
| F-04 | Put the fallback in the banner and add confirmation text | Planner platform owner; the Dispatch training lead verifies the timed walk-through | 30 Oct 2026 | Timed walk-through passes |

Do not extend the pilot to more depots until F-01 and F-02 are closed.

<!-- cs:appendix -->
## Appendix

**Evidence list.** E1 `delivery_events` export, as of 5 Oct 2026 06:00. E2 planner incident log, entries of 12 Sep, 28 Sep and 1 Oct. E3 depot notes, Harbor, 7 Sep. E4 dispatcher survey, 14 of 18 responses. E6 staging test sheet of 2 Oct 2026, rows 1 to 10.

**Production episodes behind F-01.**

| Date | Depot | Orders | Late |
|---|---|---|---|
| 12 Sep | Harbor | 71 | 55 |
| 28 Sep | North | 80 | 58 |
| 1 Oct | North | 61 | 50 |
| **Total** | | **212** | **163** |

The three episodes affected 212 orders, including 163 late deliveries. These observations establish exposure; they do not quantify how many late deliveries a guarded planner would prevent.
