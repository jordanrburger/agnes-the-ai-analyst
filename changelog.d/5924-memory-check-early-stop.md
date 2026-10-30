### Added
- **Memory checks can stop once a proposal cannot be verified.** With the `memory_check_early_stop` switch on
  (`corporate_memory_v2.check_early_stop`, off by default), an evaluation ends as soon as the best lift the
  unfinished runs could still produce is below the margin, instead of running every remaining attempt and the
  neighbouring-item runs. The proposal ends unverified with the reason `no_lift`. See `docs/corporate-memory-v2.md`.
