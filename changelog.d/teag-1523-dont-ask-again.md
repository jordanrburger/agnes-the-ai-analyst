### Added
- **"Allow for this chat" on approval cards.** With the `quick_choices` switch on, an approval card
  offers a third choice next to allow and deny: allow and don't ask again for the same action in this
  chat (key 2; deny moves to 3 and Esc). It is not offered for plans, shell commands, deletes and other actions that
  cannot be undone, while approval levels (`approval_levels`) decide what asks, or a conversation about an artifact.
