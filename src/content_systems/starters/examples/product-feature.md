# Stale-plan banner and one-click fallback: what a dispatcher sees, can do and is protected from

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/product-feature@1`.*

Reader: the planner platform owner, the dispatch console designer, the Dispatch training lead and the test lead. Owner: Head of Product. Status: for approval. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Dispatchers at North and Harbor get a banner within 20 minutes of a stale plan, one click back to the 05:00 static plan, and loaded parcels that stay on their van, from 2 Nov 2026.

<!-- cs:summary -->
## Summary

The route planner console tells a dispatcher when the hourly plan can no longer be trusted, offers a confirmed switch to the static plan, and stops a refresh from moving a parcel that is already loaded. The feature is the user-facing half of the design proposal on guarded re-planning. Decision PF-D1 below needs an answer by 9 Oct 2026.

<!-- cs:need -->
## The need

A dispatcher who runs hourly mode cannot tell a fresh plan from a stale one. When the traffic feed times out, the console keeps the previous plan and still reads "Plan current". Three production episodes (12 Sep at Harbor, 28 Sep and 1 Oct at North) left plans stale for up to 2 h 40 min and touched 212 orders, 163 of them late (planner incident log E2, verified). In a survey, 6 of 14 dispatchers could not find the static-plan control unaided (E4, verified; four did not answer). Today a dispatcher notices only when a driver phones about a closed road.

<!-- cs:scope -->
## Scope

| Users | Scenario | In scope |
|---|---|---|
| Shift dispatcher | Plan goes stale | Yes |
| Shift dispatcher | Parcel scanned as loaded, then a refresh runs | Yes |
| Shift lead | Approves the switch to static plan, acknowledges an unanswered banner | Yes |
| Depot manager | Reads the count of banners per week | Yes, read-only |
| Driver | Receives the corrected route | Only through the existing driver app |

**Excluded.** The seven static-mode depots, because they run no hourly refresh. Changes to the driver app, because the vendor interface is fixed. Delivery-window changes after 05:00 (F-03), because that defect is not yet reproduced. Automatic return to hourly mode, because a dispatcher must decide when the feed is trustworthy.

<!-- cs:journey -->
## User journey

Main case: Harbor, Tuesday, hourly refresh at 11:00, feed times out.

1. At 11:00 the refresh fails. The console still shows the 10:00 plan and its age, "Plan 1 h old".
2. At 11:20 a banner appears over the route list: "Plan stale since 11:00. Use static plan." A sound plays once.
3. The dispatcher selects "Use static plan" in the banner. A dialog states: "This keeps today's saved manual edits and discards edits made on the stale plan since 10:00."
4. The dispatcher confirms. By 11:21 the console shows "Static plan (05:00) with manual edits".
5. Vans released after that follow static routes.

Variant A: the dispatcher does not act. After 10 minutes the banner escalates to the shift lead's console.

Variant B: the feed recovers at 11:30. The console shows "Feed healthy" but stays on the static plan until the dispatcher selects "Enable hourly mode".

<!-- cs:behavior -->
## Behavior

**States.** Plan current, Plan stale, Static plan active, Hourly paused. Current becomes stale when no successful refresh has finished 20 minutes after it was due. Stale becomes Static plan active on confirmed switch. Static plan active becomes Current only on "Enable hourly mode".

**Staleness threshold.** 20 minutes by default, configurable per depot from 10 to 30 minutes. The default is open decision PF-D1.

**Banner.** Text, an icon and one sound, never colour alone. It stays until the plan is current or static. It cannot be dismissed without choosing an action.

**Permissions.**

- A dispatcher may switch to the static plan, once the shift lead has approved in the depot channel.
- Only the Head of Dispatch may change the threshold.
- Only a shift lead may acknowledge an escalated banner.

**Static plan.** The 05:00 plan plus the day's saved manual edits. If the 05:00 job failed, the console offers the last manual plan and says so.

**Load pinning.** From the loaded scan onward a parcel stays on its van through every refresh. A refresh may reorder that van's stops. A dispatcher may unpin a parcel; the unpin is logged with the dispatcher's name and the time.

**Defaults and limits.**

- Banner escalates after 10 minutes without action.
- Unpin log keeps 90 days.
- The static plan is never deleted by the feature.

**Errors.**

| Condition | Message | Recovery |
|---|---|---|
| Switch control fails twice | "Could not switch. Call platform on-call." | Runbook rule R1 |
| Static plan missing | "05:00 plan not found. Last manual plan shown." | Confirm with shift lead; call on-call |
| Unpin without permission | "Only a dispatcher may unpin." | None |

<!-- cs:acceptance -->
## Acceptance examples

| ID | Given | When | Then |
|---|---|---|---|
| AC-1 | Hourly mode, feed blocked | A refresh is due at 11:00 | The banner shows by 11:20; 10 of 10 runs |
| AC-2 | The banner is showing | The dispatcher selects "Use static plan" | A confirmation dialog names the discarded edits |
| AC-3 | The dialog is open | The dispatcher confirms | The console reads "Static plan (05:00) with manual edits" within 30 seconds |
| AC-4 | The banner is unanswered | 10 minutes pass | The shift lead's console shows the banner |
| AC-5 | A parcel is scanned as loaded | 20 forced refreshes run | The parcel stays on its van every time |
| AC-6 | A pinned parcel blocks a better route | The dispatcher unpins it | The parcel can move, and the log holds the name and time |
| AC-7 | The 05:00 plan is missing | The dispatcher selects "Use static plan" | The last manual plan is shown with the missing-plan message |
| AC-8 | Static plan active, feed healthy | Nobody acts | The depot stays on the static plan |
| AC-9 | Ten dispatchers, first sight of the banner | A timed walk-through | At least 9 reach the static plan within two minutes |

AC-1, AC-5 and AC-9 are the design proposal's AT-1, AT-2 and AT-3.

<!-- cs:release -->
## Release

**Eligibility.** North and Harbor only, enabled by a per-depot setting.

**Dependencies.** Planner 0.9.4, owner Planner platform owner, due 16 Oct 2026. The 05:00 static job stays and cannot be retired. Dispatcher drills need the Dispatch training lead in the shadow week.

**Migration.** No data moves. Existing manual edits carry over because the static plan already stores them.

**Staged exposure.** Shadow week 26 Oct to 1 Nov: banner and fallback visible, no live route changes, drills run. Live 2 Nov to 27 Dec. Exit test for each stage: AC-1 to AC-9 pass.

**Switch off.** The depot setting returns the depot to static mode in 5 minutes; the banner disappears with hourly mode.

<!-- cs:measurement -->
## Measurement and open questions

| Measure | Baseline | Target | Guardrail |
|---|---|---|---|
| Time from stale plan to static plan | Not measured; 2 h 40 min on 12 Sep | Median under 3 minutes after the banner | No stale plan unflagged beyond 20 minutes |
| Dispatchers finding the fallback unaided | 8 of 14 (E4) | At least 9 of 10 in the drill | Drill uses the final console build |
| Loaded parcels moved without an unpin | 17 orders in six weeks (inferred) | 0 | Route kilometres up by no more than 3% |

**Open questions.**

- **PF-D1.** Is the staleness threshold 20 or 30 minutes? Recommended: 20. Owner: Planner platform owner, Head of Dispatch consulted. By 9 Oct 2026.
- Should depot managers see the unpin log? Owner: Head of Product. By 23 Oct 2026.

<!-- cs:appendix -->
## Appendix

**Banner copy by threshold.** Takeaway: the banner always names the time the plan went stale, so a dispatcher can judge exposure without opening another screen. Text equivalent: the table.

| Threshold | Shows at | Example text |
|---|---|---|
| 20 minutes | 11:20 for a 11:00 refresh | "Plan stale since 11:00. Use static plan." |
| 30 minutes | 11:30 for a 11:00 refresh | "Plan stale since 11:00. Use static plan." |

**Sources.** E2 planner incident log, entries of 12 Sep, 28 Sep and 1 Oct. E4 dispatcher survey, 14 of 18 responses. F-01 to F-04 in the findings report on planner 0.9.3.
