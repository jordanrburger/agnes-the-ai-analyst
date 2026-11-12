# Artifacts and apps: open counts for every item, and an audited view

**Date:** 2026-10-26
**Issue:** #5398 (admins cannot see how much artifacts and hosted apps are used)
**Supersedes:** the approach of draft PR #5611 (switches that turned per-item tracking on for new items)
**Status:** step 1 agreed with the product owner; step 2 recorded for later

## Why

Admins running a rollout need to know which artifacts and apps people use: to report
adoption, retire unused apps and decide what to invest in. Today an item's opens are
recorded only when its owner turned tracking on (`artifacts.readership_enabled`,
`data_apps.usage_tracking`), which almost nobody does, so the admin lists show "—".

Looking into it found a related gap in the audit trail:

- A signed-in person opening an artifact's link on the reader host leaves no audit row.
  The reader-host routes are `exempt:noise` (`src/audit_posture.py`) because the original
  artifacts design (`2026-09-15-publications-design.md` §17) expected page views to be
  "counted by wave-2 statistics instead"; wave 2 then made those statistics opt-in per
  artifact. The same design named the fallback: an audited view, sampled.
- Hosted apps already audit every signed-in visitor on an app subdomain
  (`data_app.access`, at most one row per user and app per 15 minutes,
  `app/data_apps_subdomain.py`), but not when the app is served on the main origin under
  `/apps/<slug>/…`.

## Step 1 (this change)

### 1. Opens are counted for every item

- Every artifact and hosted app records its opens, whatever the owner's tracking
  setting. An open is what is recorded today: a reader-host page load of an artifact
  (`ArtifactsService.record_read`), a document navigation through the app proxy
  (`app/api/data_apps_proxy.py::_record_open_if_tracked`), at most once per reader per
  item per 15 minutes.
- Open counts (opens and distinct people) are shown for every item to everyone who can
  see it: the Opens column of the artifacts list, the apps list, and the admin apps list.
- The owner's tracking setting keeps today's meaning for **names**: the Access analytics
  readers table and the app Usage viewers list show only opens recorded while tracking
  was on, so a reader who was never told reads are recorded is never listed by name.
  Every recorded open therefore carries whether it was recorded with tracking on:
  - `artifact_reads.named` (boolean; existing rows are `true`, they were all recorded
    with readership on),
  - `data_app_usage_days.named_opens` (count of the day's opens recorded with tracking
    on; existing rows get `named_opens = opens`).
- The artifact "read" webhook keeps firing only for opens recorded with readership on.
- Gated by the rollout switch `open_counts` (`features.open_counts`, `purpose="rollout"`,
  `default=False`, `issue=5398`). Off: recording and display behave exactly as today.

### 2. Opening an artifact is audited

- A signed-in reader opening an artifact on the reader host writes `artifact.view`
  (who, when, client IP from the audit middleware, version and route in `params`), at most
  once per user per artifact per 15 minutes through a `WindowedAuditGate`, like
  `data_app.access`. Anonymous public-link visitors and an admin's view-as open write
  nothing.
- A signed-in visitor of an app served under `/apps/<slug>/…` writes `data_app.access`
  with the same window, as a subdomain visitor already does. A request that already went
  through the subdomain middleware is not logged twice.
- This closes an audit gap and is not behind a switch.

### Not in step 1

- The owner's tracking control and its default stay as they are.
- No owner notification, no reader notice changes, no retroactive counts.

## Step 2 (later, needs the product owner's decision on who sees what)

The product owner's model for a detailed access log, recorded here so it is not lost:

- An instance setting for the default: tracking on (owner may turn it off) or off (owner
  may turn it on), applying to every item whose owner has not chosen.
- A rule: final artifacts always have it; the owner cannot turn it off.
- With step 1 every open is already collected and audited, so these become rules about
  who sees the access log, not about what is collected.
- Hosted apps need a notice for the people opening them before any default-on mode.
