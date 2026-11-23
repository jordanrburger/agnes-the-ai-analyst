### Changed
- **Agent settings and schedules changed from chat follow the person's approval level.** Behind
  `features.settings_follow_approval_level` (off by default): in the owner's live chat, "Always
  ask" turns every settings change into a card, "Everything except critical" applies it at once
  with Undo and puts critical ones on a card, and "Everything" applies it at once with Undo,
  schedules included. Adding or changing a schedule and changing an existing check-before line
  are critical. Deleting the agent, raising its own autonomy, sharing it with everyone and
  removing every allowed-action limit always ask. A card that changes schedules is confirmed only
  in the browser.

### Fixed
- **Sharing an artifact from a chat with someone else's shared agent asks first.** Behind
  `features.settings_follow_approval_level`: the instant share of `chat_artifact_sharing` applies
  only in the plain chat or a chat with the person's own agent.
