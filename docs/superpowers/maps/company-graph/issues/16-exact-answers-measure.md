# 16 — What does the exact-answers measure show?

Type: task
Status: open
Blocked by: —

**Owned by the Knowledge Graph Coordinator, so don't pick it up from the frontier unasked.** That coordinator is running
the measure. This ticket exists so that [ticket 14](14-exact-answers-from-the-graph.md) stays blocked until the measure
reports.

## Question

Which real questions with exact answers fail on the graph today, why do they fail, and how long do the reads take at
scale?

## How it runs

About 15 real questions with known answers, on a synthetic graph at scale, with no LLM spend.

## Handoff

The Knowledge Graph Coordinator sends the per-question verdicts and timings to this map's session. They go in Results below,
in the form ticket 07 uses, and this ticket is then marked resolved, which unblocks ticket 14. The questions are written
generically here. Customer names and their own questions stay in that coordinator's state folder.

## Results

Not reported yet.
