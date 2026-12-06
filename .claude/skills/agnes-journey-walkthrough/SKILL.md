---
name: agnes-journey-walkthrough
description: Walk a journey through the running local Agnes as one invented persona ("walk this as Jonah on a Monday before the meeting") and return a critique, step by step, with screenshots, the UX principle each problem breaks and the three worst spots; after a change, walk it again and show before and after. Use when a designer or product owner asks for a walkthrough, a persona critique or a before-and-after of a journey, and before and after a prototype built from such a critique.
---

# Journey walkthrough

A designer names a persona and a journey. You show them how that person gets
through it in the real Agnes running on this machine: what they want at each
step, what they see, where they hesitate or go wrong, how bad it is and which
UX principle it breaks, each with a screenshot. It ends with the three worst
spots. After a change, the same walk again, and before and after side by
side.

The walk happens in the running app, by clicking. Nobody reads the code to
guess what a screen does.

## What you need

1. **The persona and the situation.** From
   [`docs/product/personas.md`](../../../docs/product/personas.md); copy the
   whole entry. When the person describes their own ("Eva, a controller, the
   day before the close"), write it in the same shape (who, wants, situation,
   success, journey and data, acts as), map it to the demo-world person and
   records closest to it and say which you picked.
2. **The journey.** One of the two in
   [`journeys.md`](../verify-agnes-app/demo/journeys.md) (artifacts list →
   detail → comments; agent → schedule → run), or the one the person names.
   Write down its start path, not its steps: finding the steps is the walk.
3. **A running instance in the right auth mode.** A persona who acts as the
   admin works in either mode. Any other needs real authentication, so the
   walk signs in as that person:

   ```bash
   AGNES_VERIFY_AUTH=real .claude/skills/verify-agnes-app/scripts/start.sh
   .claude/skills/verify-agnes-app/scripts/doctor.sh
   ```

   On a branch that is not `proto/*`, add `AGNES_VERIFY_SEED=1` so the demo
   world is there. A run dir keeps its auth mode; to switch, run `cleanup.sh`
   first (or `reset-demo.sh` with `AGNES_VERIFY_AUTH=real`).
4. **A hard state, when the situation calls for one**:
   `scenario.sh use <name>` before the walk, `scenario.sh reset` after.

## Who walks: a critic who did not build it

The walk is done by the `agnes-app-reviewer` agent, run as a subagent,
never by you in the session that built or will build the change. An agent
that knows what was built nods along. Give it this brief and nothing else:

```
Journey walkthrough, label <before|after>.
Persona (verbatim from docs/product/personas.md):
<the whole entry>
Journey: <name>, starting at <path>. Walk it until the persona reaches their
success or gives up.
Look with: look.sh --as <email> (omit for the admin) --label <persona>-<label>-s<N>
Return the walkthrough table and the three worst spots.
```

No diff, no description of a change, no findings you expect. For the "after"
walk the brief is identical except for the label: the critic is not told
what changed.

Run it in the foreground and wait for its reply (a walk takes five to ten
minutes); on a `proto/*` branch the UI flow gate holds a turn that ends while
it still runs. Two walks for two personas may run in parallel.

The reviewer's *Journey walkthrough* section says how it walks and what it
returns. Save its reply word for word to
`<run dir>/evidence/journey/<persona>-<journey>/<label>.md` (the run dir is in
`start.sh`'s output and `doctor.sh`'s). Do not retell or trim it.

## What the critique contains

One row per step, in the order the persona took them:

| # | Step (path, what they did) | Wants | Sees | Hesitates or errs | Severity | Principle | Screenshot |
|---|---|---|---|---|---|---|---|

- **Severity**: blocks the persona, gets in the way, or polish.
- **Principle**: the slug of the entry in `docs/ux-principles/` it breaks,
  or `none` when no entry covers it (say so: that is a candidate for a new
  principle, which goes through the `agnes-ux-principles` skill, not this
  one).
- **Screenshot**: the file under `<run dir>/evidence/look/`, at the width the
  situation names (a phone situation is judged at 375 px).

Then **the three worst spots**, worst first, each pointing at its row. Then
what the critic could not check.

## Show it to the person

Give them, in their language: the three worst spots with their screenshots,
the path of the full table, and one question: which spots to change. Do not
start building before they pick.

## Change, then walk again

1. Build what they picked as a prototype: `/prototype <the finding, in their
   words>` puts the checkout on `proto/<topic>` and follows the
   `agnes-ui-flow` skill (its before capture, gate, reviewer and handoff
   note apply as usual).
2. Run the same walk with the label `after`, from the same brief.
3. Write `<run dir>/evidence/journey/<persona>-<journey>/compare.md`: for each
   row of the before table, `fixed`, `still there` or `changed`, with the
   before and after screenshot side by side; then any new finding of the after
   walk. Match rows by step and by what the persona sees, and quote both
   reports; the judgement on each row is the critic's, not yours. Link each
   screenshot as `../<label>/<file>` (`<label>` is its folder under
   `<run dir>/evidence/look/`): the handoff copies `compare.md` to
   `prototype/screens/<persona>-<journey>/` and the screenshot to
   `prototype/screens/<label>/`, so the link holds there.
4. Hand over as the `agnes-ui-flow` skill says, with `compare.md` among the
   before-and-after material: pass the folder `<run dir>/evidence/journey/<persona>-<journey>`
   and each screenshot `compare.md` names to `prototype_handoff.py init --screens`.

## Limits to say out loud

- An AI persona finds problems with orientation, words, steps and states. It
  does not know what real people need or how often they come. Important
  conclusions are checked with a few people.
- The demo world is small and invented; numbers, names and volumes are not a
  real company's. `seed-demo.sh --many` gives volume when the situation needs
  it.
- In dev mode every request acts as `dev@localhost`; a non-admin persona walked
  in dev mode is not that person. Use real-auth mode or say so.
- `look.sh` stays on the app's own address. A step that opens a new tab or the
  Artifacts reader host (`artifacts.localhost`: the review page, the reader)
  cannot be walked with it; the critic reports that step as not checked.
