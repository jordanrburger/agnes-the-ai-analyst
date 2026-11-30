### Removed
- **The agent panel on the Agents page is the compact panel on every
  instance.** The `compact_agent_panel` switch is gone, together with the
  wider tabbed panel it switched back to. The `inline_agent_output` switch is
  gone too, because it only changed that tabbed panel. A
  `features.compact_agent_panel` or `features.inline_agent_output` key left in
  `instance.yaml` or the overlay is ignored. `GET /api/v1/wallet/mandates?usage=true`
  now always adds the usage fields. See the Agents guide, *The agent panel*.

### Changed
- **The compact agent panel gets what only the tabbed panel had.** A running
  run's details offer **Stop** again, the **Place** and **Responsibilities**
  cards show where People is on, and an agent's conversation on the Agents
  page shows **Computer** before its first message, so you can open the
  agent's computer to sign in before you write.
