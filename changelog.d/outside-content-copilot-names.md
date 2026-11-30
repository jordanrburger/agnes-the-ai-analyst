### Fixed
- **A web chat that only used Agnes's own tools no longer says it read content from outside Agnes.**
  On the Copilot engine with a Claude model, the banner listed Agnes tools and `bash` as unclassified
  outside sources, so admin changes the person's approval level allows automatically waited for manual
  approval in nearly every conversation. Copilot tool names are now recognised whichever model serves
  the chat, and the upgrade removes the marks already recorded for Agnes's own tools from existing
  conversations. Marks for `bash`, web and search tools, connectors and unrecognised tools stay, because
  whether those read outside content depended on the call itself.
- **The outside-content banner is short enough to read.** It says what happened in a heading and what
  it means in one sentence; the list of sources sits folded under "What it read", one per line, instead
  of running through the sentence.
