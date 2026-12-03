---
name: agents-ui-audit
description: Audit the Agents page (/agents, the agent conversation, the agent panel and what opens from them) for UI/UX imperfections, then fix and re-audit until a round comes back with no findings. Use before shipping a visible change to the Agents page, when someone reports odd spacing, loading jumps or touch problems there, or for a periodic check of the page. It covers a local instance whose switches match a reference instance, a seeded account, and a fresh auditor agent per round.
---

# Agents page UI/UX audit

The bar is [`.claude/rules/agents-ui.md`](../../rules/agents-ui.md). That file
came out of an 18-round audit (TEAG-3063). This skill is how to hold that bar:

1. run the page locally the way users see it;
2. have a fresh auditor look for faults;
3. fix the faults;
4. audit again, until a round finds nothing.

## 1. Run the page

1. **Launch** a throwaway instance with
   [`verify-agnes-app`](../verify-agnes-app/SKILL.md) in dev auth mode.
   - The launcher rebuilds on edit by default, so your fixes reach the page on reload.
   - The watcher does not pick up edits to `web/src/build-plugins/*`. Restart
     it after you change one.
2. **Match the switches** to the instance whose behaviour you are fixing,
   usually production. Then say which instance you matched, because dev and
   production differ in about 70 switches.
   1. Save that instance's `GET /api/admin/server-config` as JSON. Use an admin
      PAT you already have, and send it from a header file, never on the
      command line.
   2. Write the overlay:
      `PYTHONPATH=. .venv/bin/python .claude/skills/agents-ui-audit/scripts/match_switches.py ref.json --out <run dir>/state/data/state/instance.yaml`.
      Then restart uvicorn. It writes every value the reference set explicitly, whatever the source: config, environment or preset.
   3. Prove it. Save the local server-config the same way and run
      `match_switches.py ref.json --check local.json`. It must print
      `0 differences, 0 switches on one side only`. A switch on one side only
      means the two builds differ, so match the build first.
3. **Seed** with `.claude/skills/agents-ui-audit/scripts/seed.sh`.
   - `--reset` rebuilds the runs. It is destructive. It picks agents by owner
     and name, not by how they were made: every agent `dev@localhost` owns
     whose name is a seeded name, plus the default agent. For those agents it
     deletes every run and schedule, and every conversation `dev@localhost`
     has with them, including the ones you made by hand. Dana's shared agents
     are not touched.
     Use it only on a throwaway verify instance.
   - It gives `dev@localhost` agents in every state: healthy, failed, needs
     you, running, draft, a long name, shared from another person, and with
     unread posts. It also gives them transcripts with SQL blocks, and
     schedules.
   - It writes runs and messages straight through the repositories, because
     no LLM runs locally. That makes it a way to set up the page's state. It
     is not evidence that a feature works.
   - The running run turns into "running too long" an hour after the seed.
     Re-seed when you need it fresh.
4. **Compare** the local page with a screenshot from the reference instance
   before you start, if you have one.

## 2. Audit

- **Who audits.** Start a fresh subagent for every round. Use the strongest
  model available; the TEAG-3063 rounds used Fable. Give it
  [`brief.md`](brief.md) with the placeholders filled in, the round number,
  and the previous round's `FINDINGS.md`.
- **No anchoring.** A fresh agent is the point: do not tell it what you fixed
  or why you think it holds.
- **Where the work goes.** Keep every round in its own directory in your
  scratchpad (`round<N>/`), never in the repository.
- **Scope.** The whole page for a periodic audit. The change and everything
  around it for a pre-ship check, and that includes the loading of the
  regions it lives in.
- **Cleanup.** The brief forbids simulators. Check afterwards that the auditor
  did not boot one:
  - `xcrun simctl list devices booted` and `adb devices` show nothing it
    started;
  - `pgrep -fl 'SimMetalHost|DTServiceHub|MTLCompilerService|qemu-system'` is
    empty.

## 3. Fix

- **Read before you fix.** Read every finding against `agents-ui.md`, the
  frontend decisions and the UX principles.
- **A finding against a written decision.** Answer it in the round's
  `RESPONSE.md` with the decision it hits. Do not change the code for it.
- **A new kind of fault.** If a finding is a kind of fault `agents-ui.md` does
  not cover yet, add the rule there in the same PR. Then the next element
  follows it from the start.
- **Fix the cause, not the symptom.** A gate that a new query bypasses, a
  hit-area rule that changes layout, a measurement loop.
- **Watch your own fixes.** Rounds 9 to 11 of TEAG-3063 were regressions that
  earlier fixes caused. After every fix, re-run the earlier rounds' scripts
  for the area it touched.
- **Prove the fix.** Use the same script the auditor used, with the numbers
  from before and after. Then run the gates in
  [`verify-agnes-change`](../verify-agnes-change/SKILL.md). `web/` changes also
  need `pnpm check` (run it from `web/`) and the `agnes-reviewer-ui` review.
- **The response.** Write `RESPONSE.md`: what you fixed, what you left out by
  decision, and the local differences the auditor should ignore.

## 4. Repeat

- Give the next round the previous findings and your response.
- Stop only when a round's top line is `NO FINDINGS`.
- A round that finds only low-severity issues is not the end.
- A finding you decline by decision does not need to come back as
  `NO FINDINGS`. It needs to be listed under "Checked and dismissed", with
  the decision.

## Cleanup

Do the cleanup even after a failed round:

- run [`verify-agnes-app`](../verify-agnes-app/SKILL.md)'s cleanup;
- `lsof -nP -iTCP:<port> -iTCP:<pg port> -sTCP:LISTEN` prints nothing;
- the simulator check from step 2 is clean.

## Scripts

All of them are in `scripts/`. Run them from the repository root.

| Script | What it does |
|---|---|
| `seed.sh [--reset]` | Seeds the busy account on the verify instance; `--reset` first deletes the runs, schedules and `dev@localhost` conversations of the seeded agents and the default agent. It follows `AGNES_VERIFY_PORT` like the verify-agnes-app helpers. |
| `match_switches.py REF --out FILE \| --check LOCAL` | Writes a live overlay that matches a reference server-config, or diffs two of them. Needs `PYTHONPATH=.`. |
| `filmstrip.py URL OUT [--w --h --device --dark --fast --warm]` | Screenshots of one throttled load, every 120ms (Chromium, 4× CPU, 1.5 MB/s, 150ms latency). A fresh context has empty storage; `--warm` records a reload after a settled first visit, with the HTTP cache cleared so the bundles load throttled again. |
| `sheet.py OUT [cols]` | A contact sheet of a filmstrip. |
| `first_paint.py URL OUT [--w --h --device]` | Landmark boxes in the server skeleton, in React with no data, and loaded. The x and y of every landmark must match across the three; the width of a text line may differ. `--device` runs in WebKit. The `CancelledError` tracebacks on stderr are Playwright dropping the requests it held for the second stage; send stderr to `/dev/null`. |
