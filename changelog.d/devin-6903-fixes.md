### Fixed
- **A new run limit on an agent that had none applies at once.** Setting
  `max_turns`, a tool timeout, a run budget or a run time on an agent that used
  the instance's ceiling counted as raising it, so even a tighter limit waited
  on a card in the owner's own chat. A limit now waits only when it is above
  the one in effect, an unset limit counting as the instance's ceiling.
- **Two memory bench stacks no longer share files.** With a non-default
  `BENCH_PREFIX`, `scripts/bench_memory/stack.sh` keeps its instance state,
  engine checkout and pnpm store under that prefix, so `reset` and `down` of one
  stack leave the other alone.
