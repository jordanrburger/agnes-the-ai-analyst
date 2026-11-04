### Internal
- **The release regression says when its tests did not run.** A candidate cut before the
  release regression reached its release branch (no `tests/remote/shards.yaml`) now stops S0
  with that reason, and a run that stops before its tests posts "the tests did not run, no
  verdict" with only the stage that stopped it, instead of a list of every later stage and
  zero counts.
