### Internal
- **The company-brain evaluator can now run Test B against a real graph.** `run_eval` gains `build-company`,
  `pin-build`, `load-build` and `score-build`. `check --kind graph` refuses an empty graph and reports each arm's
  graph tool use, plus an extraction score beside the verdict. `scripts/bench_memory/stub_stack.sh` starts a free
  stack for it. Paid runs still need approval. See `docs/eval/company-brain-evaluator-runbook.md`.
