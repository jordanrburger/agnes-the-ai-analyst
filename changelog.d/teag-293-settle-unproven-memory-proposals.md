### Added
- **Memory proposals the checks show no gain for can settle without a person.** With the
  `memory_settle_unproven` switch (`corporate_memory_v2.settle_unproven`, off by default) and
  `approval_policy: auto`, a new memory item the assistant already answers right without it is
  closed as already known: rejected by policy with a system note and an audit row, its check
  evidence kept. When the answers fail with and without the change, its checks are drafted again
  once and re-run; if they still fail, it waits for a person as "checks could not show this helps"
  instead of a bare "not enough gain". Updates, conflicts and retirements are never closed this way.

### Fixed
- **Memory checks no longer ask the assistant to query tables it cannot read.** The check job
  drafted table expectations against every registered table, but the checks run as the check
  runner's account, which reads fewer, so such a check failed with and without the change and the
  proposal ended "not enough gain" though the answer with it was right.
