### Added
- **Brain autopilot can share company knowledge with everyone.** A new setting,
  `corporate_memory_v2.autopilot_reach`, decides who knowledge reaches under
  Brain autopilot. Set to `everyone`, new and changed knowledge is proposed for
  everyone and Agnes may widen a fact kept for one group, except facts in a
  domain listed under `corporate_memory_v2.sensitive_domains` (for example HR or
  Legal), facts from a private conversation, and facts holding a secret, which
  Agnes rejects. `agnes admin memory autopilot widen` (`--dry-run` first)
  widens the facts already kept for a group, with a new revision and an audit
  entry for each, and the next Brain pages run puts them on the company
  Brain's pages. The default, `groups`, keeps today's behaviour.
