### Fixed
- **The cards an agent shows when its settings change from chat show only what
  changed.** A changed instruction text lists just the added, removed or edited
  lines, with the changed words marked, instead of the whole old and new text.
  A failed agent call reads as a plain sentence instead of a raw error code, an
  approval card names the agent you are talking to instead of Agnes, and its
  summary joins line breaks with a space instead of ↵. The secret card's reply
  points to the card below it.

### Added
- **An agent's monthly token cap can be changed from chat.** A lower cap is
  applied at once; a higher cap or removing it waits for **Apply change** on
  the card. Behind the `agent_chat_setup` switch.
