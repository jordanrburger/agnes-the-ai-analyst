### Internal
- The topic-findings agent-tool test looks for leaked conversation and user
  ids as whole words, so a random finding id that happens to contain `fc0`
  no longer fails it.
