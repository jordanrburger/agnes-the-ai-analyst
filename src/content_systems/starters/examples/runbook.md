# Switch a depot to the static plan when the route planner goes stale

*Copper Finch Meals and every number here are fictional; this is a worked example of `agnes/runbook@1`.*

Reader: shift dispatcher. Owner: Planner platform owner. Status: draft, unvalidated. Updated 6 Oct 2026; evidence as of 5 Oct 2026.

Switch a depot to the static 05:00 plan when the planner's plan is stale, verify it and recover. Not yet executed: it applies from planner 0.9.4, due 16 Oct 2026.

<!-- cs:scope -->
## Use and limits

**Use when** the console shows the banner "Plan stale since `<hh:mm>`", or the plan is more than 20 minutes older than its hourly refresh should have made it. This follows findings F-01 and the design decision on a staleness alert.

**Applies to** planner 0.9.4 and later in hourly mode, at the pilot depots. It does not apply to depots in static mode.

**Reader:** a shift dispatcher who knows the console and can approve nothing alone; destructive steps need the shift lead.

**Validation status:** drafted from the design proposal and walked through on paper with three dispatchers on 2 Oct 2026. No step has been executed on a live planner. Treat every expected result as a prediction until the first run is recorded.

**Do not use** when the console is unreachable, or when vans report wrong parcels rather than wrong routes; call the planner platform on-call at once.

<!-- cs:prerequisites -->
## Before starting

- Console access as a dispatcher at `<depot-id>`, and the depot channel open.
- The name of the shift lead on duty, `<shift-lead>`, who must be reachable by phone.
- The numbers of the vans loaded or departed in the last hour, from the van list.
- The 05:00 static plan present in "Plan history" for today.
- An incident record ready to open, `<ticket-id>`. Never paste passwords or tokens into the record or the channel; use only the placeholders.

<!-- cs:procedure -->
## Procedure

1. **Confirm the trigger.** Open "Plan status" in the console. Expect the banner "Plan stale since `<hh:mm>`". Note the depot mode shown (expected: hourly) for step 7. If the plan age is under 20 minutes late and there is no banner, stop: this runbook does not apply.
2. **Tell the shift lead.** Write in the depot channel: "Planner stale at `<depot-id>` since `<hh:mm>`; switching to the static plan." Expect an acknowledgement from `<shift-lead>` within 2 minutes. If there is none after 2 minutes, phone the shift lead. Do not perform step 4 without written approval; if approval cannot be obtained, escalate to the platform on-call.
3. **Hold departures.** Ask loaders to keep vans that have not left in the bay for at most 5 minutes. Expect no new van to leave on a stale route. If a van has already left, write its number down for step 6.
4. **Switch to the static plan.** **Destructive: it keeps the day's saved manual edits but discards edits made on the stale plan since the last successful refresh. Requires the approval of `<shift-lead>`, written in the depot channel.** Choose "Plan options", then "Use static plan", then confirm. Expect the console to show "Static plan (05:00) with manual edits" within 30 seconds. If the control is missing or the confirmation fails twice, go to "Stop and recover", rule R1.
5. **Check the loads.** Open the van list. For each loaded van, compare the parcel count with the loaded scans. Expect equal counts. If a count differs, hold that van and ask the loader to recheck before release.
6. **Release the vans.** Release the held vans on static routes. Phone each driver who left before the switch and confirm the next stop. Expect each driver to confirm within 3 minutes. If a driver does not answer, phone once more, then tell `<shift-lead>`.
7. **Record.** Open `<ticket-id>` with the depot, the original depot mode, the time the banner appeared, the time of the switch and the number of vans affected. Expect a saved record. If the ticket system is unavailable, post the same facts in the depot channel.

<!-- cs:verification -->
## Verify completion

Wait 20 minutes after step 4, then check all three.

- The console shows the static plan active and no stale banner.
- Every van that departs in those 20 minutes follows a static route.
- The "At risk" counter on the console has stopped rising.

If any check fails, treat the task as not complete and go to "Stop and recover". If all pass, record the time in `<ticket-id>`.

<!-- cs:recovery -->
## Stop and recover

**Stop and escalate when** any of these holds. R1: the switch control is missing or fails twice. R2: the static plan is not in "Plan history". R3: more than a third of the vans left on stale routes before the switch.

**For R2,** open "Plan history", select the latest manual plan, confirm it with `<shift-lead>`, and call the platform on-call.

**Return to hourly mode** only when all of these hold: the console feed status has read "Healthy" for 30 minutes; the Head of Dispatch has approved in the depot channel; the incident is recorded. Then choose "Plan options", "Enable hourly mode". Expect plan age under 10 minutes at the next refresh. If a stale banner returns, switch back to the static plan.

**Confirm the original state:** the depot mode shown in the console matches the mode written in `<ticket-id>`.

<!-- cs:escalation -->
## Escalation and maintenance

| Call | When | Hand over |
|---|---|---|
| Shift lead, `<shift-lead>` | Step 2, and any unanswered driver | Depot, time, vans affected |
| Planner platform on-call, `<on-call-contact>` | R1, R2, R3, or no recovery after 20 minutes | Depot, time, steps done, `<ticket-id>` |
| Head of Dispatch | More than 5 vans affected, or longer than 1 hour | The same, plus customers affected |

Owner: Planner platform owner. Review after every real use and by 30 Nov 2026. Last validated: not yet; the first live run replaces the paper walk-through.

<!-- cs:appendix -->
## Appendix

**Decision tree.** Takeaway: two actions need a second person's written approval, the switch to the static plan and the return to hourly mode. Text equivalent: the numbered steps above.

```
Banner "Plan stale" or plan more than 20 minutes late?
  no  -> This runbook does not apply. Stop.
  yes -> Tell the shift lead.
         Has any van left on the stale plan?
           yes -> Note each travelling van for driver contact after the switch.
           no  -> Nothing extra to note.
         Hold every van that has not departed (5 minutes at most).
         Get written shift-lead approval, then switch to the static plan.
           Did the console confirm within 30 seconds?
             yes -> Verify for 20 minutes.
             no  -> Retry once. Still no: call the platform on-call.
```

**Source of the thresholds.** The 20-minute stale limit is the recommended answer to decision DP-D2 in the design proposal; if the decision lands on 30 minutes, change it here and in the console banner together.
