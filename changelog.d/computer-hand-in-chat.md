### Fixed
- **An agent's request for your hand is now a card in the conversation with its live screen.** Take control
  and Hand back work right on the card, no side panel opens, and the card folds into one line once handed
  back. The agent's browser stays open on the page it stopped at while it waits (up to 30 minutes), so the
  screen you take is no longer black, and the screen has no noVNC control bar any more: Agnes serves its own
  viewer, which says when the screen is not answering instead of showing black. Agents now ask only for the
  one step they cannot do (a captcha, a phone code, card details) and carry on with the rest themselves.
  If the agent's browser closed after 30 minutes of waiting, the card says so and one button asks the agent
  to reopen the page and ask once more. Hand back's message to the agent is no longer shown in the
  conversation.
