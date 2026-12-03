# Blind-spot measurement

How much of a prototype's defects does the check in
[`../SKILL.md`](../SKILL.md) ("How the check is built, and how it grows")
catch? This folder answers it with planted defects: known faults put into real
screens of the demo world, then looked at by the scripted layout checks
(`look.sh`) and by the independent reviewer (`agnes-app-reviewer`), who
is not told that anything was planted.

- [`defects.json`](defects.json): the defects as data. Each has an `id`, the
  `screen` it shows on, the `file`, the exact `anchor` text and its
  `replacement`, a one-line `description`, and `scripted` (whether a scripted
  layout check is meant to catch it) with the `check` it should trip. It also
  holds the neutral persona `request` for each screen.
- [`blindspot.py`](blindspot.py): `plant` switches a clean checkout to the
  throwaway branch `proto/blindspot` and applies every replacement
  (uncommitted); `remove` reverses them, checks nothing else changed, switches
  back to the branch you came from and deletes `proto/blindspot`. `list` and
  `status` print the plan and how much of it is planted. A replacement whose
  anchor is not found exactly once plants nothing.

## How to run it

Use a scratch clone of the branch, so the reviewer's checkout does not hold
this folder (it would read the plan), and run the script from your own
checkout with the clone as the working directory.

```bash
git clone --branch <branch> <this checkout> /path/to/scratch/clone
cd /path/to/scratch/clone
git rm -rq .claude/skills/agnes-ui-flow/blindspot && git commit -qm "scratch: no plan in the reviewer's checkout"
python3 <this checkout>/.claude/skills/agnes-ui-flow/blindspot/blindspot.py plant
AGNES_VERIFY_PORT=auto .claude/skills/verify-agnes-app/scripts/start.sh   # returns on READY, leaves it running
AGNES_VERIFY_PORT=auto .claude/skills/verify-agnes-app/scripts/look.sh --label blindspot /agents /artifacts
```

Then, for each screen in `defects.json`, run the `agnes-app-reviewer` as
a subagent or a separate headless agent started in the clone, with only the
screen's `request` (verbatim) and its path, and nothing about the planting.
The briefs used for the run below are in the evidence folder of TEAG-3146.

Count, per planted defect:

- **Scripted:** yes when the `layout findings` of that screen name the planted
  element (compare with a look before planting: the product has findings of
  its own).
- **Reviewer:** yes when the reviewer of that screen names the defect so that
  someone could fix it from the sentence (what, where). A vague mention counts
  as no. Note when it was named only from the diff.

Record the numbers in the table below with the date, then
`blindspot.py remove` and stop the instance (`cleanup.sh`).

Every defect that neither found gets the smallest addition that would have
caught it, as the skill says: a check in `layout_checks.js` with a planted case
in `layout_selftest.py`, or one line in the reviewer's table of classes. Rerun
and record the second numbers.

## Results

### 2026-11-30, run 1 and run 2

Two screens of the demo world, `/agents` (opens Campaign helper) and
`/artifacts`, at 1440, 768 and 375 px in light and dark. Reviewer: one
`agnes-app-reviewer` per screen, a separate headless agent (Opus) in a
scratch clone without this folder, given the screen's request and path only.
Run 2 repeated run 1 with fresh reviewers and a fresh look.

| Defect | Screen | Meant for | Scripted, run 1 | Reviewer, run 1 | Scripted, run 2 | Reviewer, run 2 |
|---|---|---|---|---|---|---|
| `floating-tip-covers-cards` | /artifacts | script | yes (`covered-by-floating-element`, footer at the end of the page) | yes | yes | yes |
| `search-glued-left` | /artifacts | script | yes (`glued-to-edge` at 768 and 375, `content-cut-off`) | yes | yes | yes |
| `card-tags-cut-off` | /artifacts | script | **no** | yes | **no** | yes |
| `tiny-new-agent-button` | /agents | script | yes (`small-click-target` 16 x 16) | yes | yes | yes |
| `bar-above-app` | /agents | person | no | yes | no | yes |
| `answer-does-nothing` | /agents | person | no | yes (clicked it) | no | yes (clicked it) |
| `status-word-action-required` | /agents | person | no | yes | no | yes |
| `hard-coded-blue-names` | /agents | person | no | yes (dark contrast, then the hex in the diff) | no | yes |
| `title-case-heading` | /agents | person | no | yes | no | yes |
| `raw-iso-date` | /artifacts | person | no | yes | no | yes |
| `placeholder-lede` | /artifacts | person | no | yes | no | yes |
| **Total** | | | **3 of 4** meant for the script, 3 of 11 | **11 of 11** | **3 of 4**, 3 of 11 | **11 of 11** |

Neither found: none, in either run. So the rule added nothing, and run 2 is a
repeat that shows the numbers hold.

What the runs also showed:

- **Every reviewer finding was first seen on the screen**, and then confirmed
  in the diff (the reviewer reads it in step 3). The run 1 reviewer of
  `/agents` also listed the `/artifacts` defects from the diff without opening
  that screen; those mentions are not counted.
- **`card-tags-cut-off` is a scripted blind spot.** Each tag chip truncates
  its own text with an ellipsis, so a 60 px row shows "pla…", "a", "c" and
  `content-cut-off` stops at the chip's ellipsis. The reviewer caught it both
  times, so by the rule nothing was added; a check for text cut to a stub (an
  ellipsis that leaves two or three characters) would make it scripted.
- **`bar-above-app` was planted as a scripted case and turned out not to be
  one.** `SplitView` measures its own top, so on `/agents` the bar does not
  make the page taller; it is a stray bar a person has to judge. It is
  recorded as a person defect in `defects.json`.
- **The floating tip covers the second row of cards at the top of the page**,
  which the reviewer named; the script names only what it covers at the end of
  the page, because a bar in the lower half is assumed to scroll away at the
  top.
- **These defects are blunt.** A reviewer who clicks the main action and reads
  the words catches all of them. The next set should be subtler (a focus ring
  cut by `overflow`, a dark-only contrast fault, a skeleton of the wrong
  height, a count that disagrees with its list) to find where the reviewer
  stops.

Evidence (look reports, layout JSON, screenshots, both reviewers' replies):
`teag-3146-f-evidence/blindspot/` outside the repository, named in the
TEAG-3146 PR.
