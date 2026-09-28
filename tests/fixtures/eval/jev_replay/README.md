# Jev replay fixtures

A frozen, paid-for run over `../planted_corpus_small`, so the Jev stage can be
regression-tested against what was actually measured at zero cost and with no
network:

| file | what it is |
|---|---|
| `haiku_result.json` | `dataclasses.asdict(ArmResult)` from the `haiku` arm (`claude-haiku-4-5-20251001`) over all 23 documents |
| `claims_sent.json` | the exact gate claims Jev was sent — text and the document each was judged against |
| `gate_verdicts.jsonl` | `jev-1.13.0` gate verdicts, one per unique edge in that result (41) |
| `gate_verdicts_other_citations.jsonl` | `jev-1.13.0` verdicts for the 6 (edge, document) citations the recorded run never judged — it gated the merged result, judging each edge against its first cited document only |
| `pair_verdicts.jsonl` | `jev-1.13.0` adjudication verdicts, one per same-type entity pair (90) |

**Not regenerable.** A fresh Haiku run samples different edges, and a fresh
Jev run is a different model call; either would change the numbers
`tests/test_bench_jev_replay.py` pins. That is the point: the test pins the
port to the measurement, not to a re-roll of it. Replace these only
deliberately, with the pinned numbers updated in the same change.

Synthetic data only: every document cited is from the planted corpus.
