### Fixed
- **A colliding Conversation Topic name no longer falls back to one person's conversation.** When
  the model's proposed name for a new Topic matches another Topic's name, it gets one retry. If the
  retry still matches, the Topic used to take the label of its most central conversation. It now
  keeps the model's proposed name with a short suffix such as " (2)".
