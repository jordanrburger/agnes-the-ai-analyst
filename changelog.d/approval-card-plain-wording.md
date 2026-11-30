### Fixed
- **Approval cards say what the agent wants to do in plain words, for every built-in tool.** A card for a tool
  without its own wording used to read like "Agent conversation get?" with an agent's raw id under it. Each
  built-in tool now has a written sentence ("Read your conversation with “Sales bot”?"), an agent is named by its
  name when you can use it, and an internal id never appears in the sentence.

### Removed
- **The Plain-language approval cards switch (`features.plain_approval_cards`).** Every instance now shows the plain
  sentence on every approval card. A leftover value in the server config is ignored; send null to remove it.
