### Internal
- **New `stale-pr-sweep` dev skill.** Classifies every open PR idle for more
  than a day by where it fell out of the ready → Devin → auto-approve →
  merge-queue chain, reads `devin-clean-approves.yml`'s own log rather than
  re-deriving its verdict, pings each author with the single unblocking action,
  and escalates only what a human must approve (bot-authored and
  outside-collaborator PRs, and an open `release:` cut that freezes
  `daily-cut.yml` behind it).
