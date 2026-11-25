### Fixed
- **A connection card in a chat now shows what the agent can really use.** A chat works without the
  person's admin rights, so the agent saw a service as not shared with an admin while the card under
  its answer said "connected". The card, `GET /api/v1/chat-connections` and
  `POST /api/v1/connection-access-requests` now answer with the chat's rights whoever asks. For an
  admin the card offers **Give me access**, or a link to the service in MCP sources when its Member
  Access or tools are not set up and nobody could be let in. An admin who paused Admin mode gets the
  ordinary request.
- **A restart no longer breaks the page you are on.** The "restarting" notice in a chat has no
  Details button that showed only `server_restarting`. A list or panel that could not load because
  the proxy answered that the server is restarting loads by itself once the server answers again;
  most, the Agents list among them, keep retrying and never show "Could not load". A page that has
  to reload for a new version reloads only once the server answers again.
- **The "can't help" card reads as suggestions, and shows which key picks which.** The buttons sit
  after "You could:", each carries its number, the first step is on the left, and the hint under
  the card reads "1–2 pick a suggestion, or just keep typing" instead of "first step" and "second
  step". The agent writes the reason in the person's language without internal state
  names, and when it showed a card that gets the missing access it no longer adds the "can't help"
  card under it.
- **An answer no longer shows its first paragraph before the rest.** When the agent ran a step the
  chat does not show (checking who you are, saving a memory) between two paragraphs of its answer,
  the first paragraph appeared alone and the second was added to the same bubble later. The whole
  answer now arrives at once.
