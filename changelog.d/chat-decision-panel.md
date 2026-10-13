### Changed
- **Questions and approvals from Agnes dock above the chat composer.** A
  question or an approval the agent is waiting on opens in one panel just
  above the input, where it cannot scroll out of view: questions one at a
  time with Back, Next and Skip, approvals as the request asked as a
  question about the real object (a page preview, the comment, the people
  and role, the command) with outcome-named buttons and a red button for
  anything that deletes. Once answered, the conversation keeps a compact
  record: the questions with their answers, or one line such as "You
  allowed: …". The inline cards remain as the fallback when the panel
  cannot load.
- **Questions can be folded away while you read.** The question panel
  collapses to its header bar and opens again with your picks kept. While a
  question or approval waits, the composer's placeholder points at it.
- **The agent builder and Slack ask approvals the same way as chat.** The
  builder's test chat asks the question in words with outcome-named
  buttons ("Share" / "Don't share", a red "Delete forever") and no longer
  offers "Allow for this session". A Slack nudge for an artifact change
  asks the same plain question with its risk underneath instead of "This
  command needs your approval", and its outcome says nothing changed.
