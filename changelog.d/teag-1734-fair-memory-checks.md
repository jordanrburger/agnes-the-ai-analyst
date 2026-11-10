### Added
- **Memory check verdicts mean what they say.** With the `memory_check_fair_scoring` switch on
  (`corporate_memory_v2.check_fair_scoring`, off by default), checks are drafted with a rule against questions
  that state their own answer, and a check whose question holds most of its answer is flagged on the proposal
  page. A neighbouring item's check fails a proposal only when it last passed cleanly with its own item and got
  worse by at least the margin; an unreliable neighbouring check is left out, named, and its item re-checked,
  and a proposal verified that way is not approved automatically until that re-check passes cleanly.
  The proposal's own checks still fail on any drop. A failed proposal says whether its own check or a
  neighbouring item's check got worse, with the counts. A waiting proposal whose only evidence was withdrawn
  says so, is never approved automatically, and under automatic approval closes after 7 days without new
  evidence. With memory check recovery also on, Loop health counts the proposals that would otherwise be approved
  automatically but wait for a neighbouring item's re-check. Stored verdicts are not re-scored. See `docs/corporate-memory-v2.md`.
