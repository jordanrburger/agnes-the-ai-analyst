### Changed
- Chat landing: suggested starters are now gated on whether the data behind them can actually be read. A question is only offered when its data package holds tables and every source connection pinned behind them is readable, so an instance with a lapsed credential no longer offers confident questions it cannot answer. Clicking a starter now sends it; only a question whose author left a `{{blank}}` in it prefills the composer instead, with the blank selected.
- Chat landing: the reach line under an agent now distinguishes "nothing assigned yet" (with a link to the builder) from "its data cannot be read right now". Blocked packages are named and counted for admins only; members are told the agent is unavailable without the infrastructure detail. A scoped agent with nothing to offer shows no suggestions rather than falling back to instance-wide ones.
- Chat landing: members on an instance with nothing connected for them now get told so, instead of the ordinary landing.

### Removed
- Chat landing: the "Suggested for you" heading, the "No suggested actions yet" panel (a dead end for members, who cannot add sources), and the trust caption.

### Fixed
- Chat landing: the metric fallback never ran — it imported `metrics_repo` where the accessor is `metric_repo`, so instances with no authored example questions got an empty slot instead of metric-definition starters.
