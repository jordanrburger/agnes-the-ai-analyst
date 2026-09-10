### Changed
- Chat landing: suggested starters are now gated on whether the data behind them can actually be read. A question is only offered when its data package holds tables and every source connection pinned behind them is readable, so an instance with a lapsed credential no longer offers confident questions it cannot answer. Clicking a starter now sends it; only a question whose author left a `{{blank}}` in it prefills the composer instead, with the blank selected.
- Chat landing: the reach line under an agent now distinguishes "nothing assigned yet" (with a link to the builder) from "its data cannot be read right now". Blocked packages are named and counted for admins only; members are told the agent is unavailable without the infrastructure detail. A scoped agent with nothing to offer shows no suggestions rather than falling back to instance-wide ones.
- Chat landing: members on an instance with nothing connected for them now get told so, instead of the ordinary landing.

- Chat landing: an agent that declares no scope now shows the same questions the plain chat does, instead of falling back to the instance-wide task set (which put the admin governance card "Who can see what?" under the agent's name). Per-agent starters are round-robined across the agent's packages so one well-authored package cannot take all four slots.
- Chat landing: zero-state card openers are short questions. They were 45-70 word instructions written for the model, which now render as the reader's own message.

### Removed
- Chat landing: the "Suggested for you" heading, the "No suggested actions yet" panel (a dead end for members, who cannot add sources), and the trust caption.

### Fixed
- Chat landing: a starter containing `{{` with no closing braces caused catastrophic regex backtracking, freezing the page for every reader (76s at 8,000 trailing characters). A question with more than one `{{placeholder}}` also leaked the second one as literal template syntax onto the card.
- Chat landing: the readiness gate could not distinguish "these sources are unreadable" from "the vault did not answer", so a transient vault failure withheld every suggestion and told admins that working sources could not be read.
- Chat landing: the metric fallback never ran — it imported `metrics_repo` where the accessor is `metric_repo`, so instances with no authored example questions got an empty slot instead of metric-definition starters.
