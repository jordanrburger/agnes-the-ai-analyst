### Internal
- Memory benchmark (`scripts/bench_memory/`): new arm `b2` measures automatic capture of personal notes on LoCoMo.
  Each session is replayed by the bench user signed in to web chat, one owner line per turn with the partner's lines
  quoted, and no instruction to save. Session analysis then captures the notes under the user's Auto setting, and
  the notebook is read through the same delivery path and gates as `b1`. The report adds the AC-4 bar from #4846
  (B2's share of the whole-history score against B1i's, and partner and temporal questions above 0) and each notebook
  arm's ingest cost per correct answer. A new `regression-locomo` tier runs that comparison without LongMemEval.
