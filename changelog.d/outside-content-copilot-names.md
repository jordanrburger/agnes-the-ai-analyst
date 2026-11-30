### Fixed
- **A web chat that only used Agnes's own tools no longer says it read content from outside Agnes.**
  On the Copilot engine with a Claude model, the banner listed Agnes tools and `bash` as unclassified
  outside sources, so admin changes the person's approval level allows automatically waited for manual
  approval in nearly every conversation. Copilot tool names are now recognised whichever model serves
  the chat.
