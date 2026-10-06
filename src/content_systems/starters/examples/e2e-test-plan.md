# Planner 0.9.4 acceptance run: 12 scenarios from stale feed to fallback, pass only if no high defect stays open

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/e2e-test-plan@1`.*

Reader: the test lead, the testers and the Head of Dispatch, who approves. Owner: Quality Review. Status: approved for the run. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Validate planner 0.9.4 with console build 2.9 on staging in 12 scenarios, 20 to 23 Oct 2026. Pass means every P1 scenario passes and no high defect is open; the criteria are fixed now.

<!-- cs:objective -->
## Objective

The run decides whether North and Harbor may enter the shadow week on 26 Oct. It covers findings F-01 (stale plan), F-02 (loaded parcel moves) and F-04 (fallback hard to find) from the findings report, end to end from a dispatcher's console to the van list. Not tested: the driver app, the traffic vendor's internals, the seven static-mode depots, load at 5,000 orders an hour, and restart during a refresh. F-03 awaits reproduction (register item P-03).

<!-- cs:setup -->
## Test environment

| Item | Value | Real or simulated |
|---|---|---|
| Planner | 0.9.4, hourly mode on | Real |
| Console | Build 2.9 | Real |
| Traffic feed | Stub with switches for timeout, 45-second delay and recovery | Simulated; the vendor sandbox was unavailable for the 0.9.3 review |
| Static plan job | The 05:00 job, run on the evening before | Real |
| Accounts | `qa-dispatcher`, `qa-shift-lead`, `qa-head` | Test accounts, one per role |
| Configuration | Staleness threshold 20 minutes; escalation after 10 minutes | Set per the feature spec |

Check before the first scenario: the planner reports version 0.9.4, the console footer reads 2.9, and the feed stub answers a health call within 2 seconds.

<!-- cs:data -->
## Test data

One fixture, "Harbor-400": 400 synthetic orders across 8 vans, generated from the pilot's delivery windows with names and addresses replaced by random values. No real customer data enters staging. Source: the generator script in the test repository at the tag `e2e-0.9.4`.

**Isolation.** Staging has no other users during the run.

**Reset.** Before each scenario, reload Harbor-400 and the 05:00 static plan, clear manual edits and set the feed stub to "healthy". Reset takes about 3 minutes.

**Teardown.** After the last scenario, delete accounts, disable the stub and archive the evidence folder.

<!-- cs:coverage -->
## Coverage

| Risk or requirement | P | Scenarios |
|---|---|---|
| R1 Stale plan shown as current (F-01) | P1 | S-01, S-02, S-03 |
| R2 Loaded parcel moves on refresh (F-02) | P1 | S-04, S-05 |
| R3 Fallback hard to find (F-04) | P1 | S-06, S-07 |
| R4 Static plan missing | P2 | S-08 |
| R5 Banner ignored | P2 | S-09 |
| R6 Wrong person switches plan | P1 | S-10 |
| R7 Duplicate or repeated switch | P2 | S-11 |
| R8 Return to hourly mode | P2 | S-12 |
| R9 Real vendor feed latency | P2 | Gap: sandbox unavailable |

Takeaway: R1 to R3 each have at least two scenarios, R6 has one, and R9 has none, so the run says nothing about it. Text equivalent: the table.

<!-- cs:scenarios -->
## Scenarios

| ID | Preconditions | Actions | Expected, observable |
|---|---|---|---|
| S-01 | Hourly mode, feed blocked | Wait for the refresh due at 11:00 | Banner "Plan stale since 11:00" shows by 11:20 |
| S-02 | S-01 repeated | Run S-01 ten times | Banner shows by 11:20 in 10 of 10 runs |
| S-03 | Feed delayed 45 seconds | Run one refresh | No banner; plan marked current |
| S-04 | One van loaded, a driver added | Trigger a refresh | The loaded parcel stays on its van; no van list shows it twice |
| S-05 | As S-04 | Run 20 forced refreshes | The parcel never changes van |
| S-06 | Banner showing, `qa-dispatcher` | Select "Use static plan" in the banner | Dialog names the discarded edits; after confirming, "Static plan (05:00) with manual edits" within 30 seconds |
| S-07 | Ten dispatchers, console unfamiliar | Timed walk-through from banner to static plan | At least 9 finish within 2 minutes |
| S-08 | 05:00 plan deleted | Select "Use static plan" | "05:00 plan not found. Last manual plan shown." |
| S-09 | Banner unanswered | Wait 10 minutes | Banner shows on the `qa-shift-lead` console |
| S-10 | Switch attempted without approval in the depot channel | Select "Use static plan" | Dialog blocks confirmation and names the shift lead |
| S-11 | Static plan active | Select "Use static plan" again | No second switch; message "Already on static plan" |
| S-12 | Static plan active, feed healthy 30 minutes | Select "Enable hourly mode" | Plan age under 10 minutes at the next refresh |

<!-- cs:failures -->
## Failure and recovery cases

- **Denial.** `qa-dispatcher` tries to change the threshold. Expected: "Only the Head of Dispatch may change this." Induce: use the dispatcher account on the settings page.
- **Interruption.** The console connection drops after confirmation but before the message appears. Expected: after reconnection the console shows the true state, static plan active, never a half-switched state. Induce: block the console port for 20 seconds.
- **Retry.** The switch fails twice. Expected: "Could not switch. Call platform on-call." and no change of plan. Induce: stop the console service for 40 seconds.
- **Duplication.** Two dispatchers confirm the switch at the same moment. Expected: one switch, one log line, and the second sees "Already on static plan". Induce: two sessions, confirmations within 2 seconds.
- **Recovery.** The feed returns while the static plan is active. Expected: the depot stays on static until a dispatcher chooses hourly mode (S-12). Induce: set the stub to healthy.

<!-- cs:execution -->
## Execution and evidence

| Group | Owner | Dates |
|---|---|---|
| S-01 to S-05, failure cases | Test lead | 20 to 21 Oct 2026 |
| S-06 to S-12 | Tester, with Dispatch training lead for S-07 | 22 to 23 Oct 2026 |

Evidence per scenario: a screen recording, the console log extract with timestamps and the van list before and after. Defects go in the register as P-numbers with a severity: **High**, customers would receive late or wrong orders and no operator is warned; **Medium**, wrong orders in limited volume or a workaround is needed; **Low**, recovery is slower. A defect found twice is one record.

<!-- cs:exit -->
## Exit criteria

Fixed on 6 Oct 2026, before the run, and not revised afterwards.

- All P1 scenarios pass: S-01, S-02, S-04 to S-07 and S-10.
- S-02 passes 10 of 10 and S-05 passes 20 of 20; a single failure fails the scenario.
- No High defect is open; Medium defects have an owner and a date.
- P2 scenarios that do not run are listed as untested, never counted as passed.

Approver: Head of Dispatch. If the run fails, shadow week moves to the first Monday after the retest passes.

<!-- cs:appendix -->
## Appendix

**Sign-off template.** Run date, build versions, scenarios passed, failed, blocked and untested, open defects by severity, approver's name and decision, and the date of the decision.

**Sources.** F-01 to F-04, findings report on planner 0.9.3. Register items P-01 to P-04 and P-09. Design proposal on guarded re-planning, acceptance tests AT-1 to AT-3, here S-02, S-05 and S-07.
