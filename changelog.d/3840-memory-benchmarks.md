### Internal
- **Offline memory benchmark for LoCoMo and LongMemEval** (`scripts/bench_memory/`, design in
  `docs/superpowers/specs/2026-10-08-memory-benchmarks-design.md`). It runs the
  `regression`, `prepublication` and `publication` tiers against a local Agnes
  brought up by `scripts/bench_memory/stack.sh`.
  - Arms: no memory, full context, raw-turn retrieval, and Memory Notes ingested
    through real agent turns, plus an end-to-end agent answer.
  - Judges: LongMemEval's official prompts, and LoCoMo's official F1 with the
    Mem0-paper judge.
  - Instance cost per phase, read from the `llm_calls` ledger.
  - A capture-versus-retrieval breakdown of every wrong notebook answer.
  - Datasets download at run time and are never committed.
