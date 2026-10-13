### Fixed
- **The chat's welcome screen no longer sits on top of a conversation.** When
  a chat's earlier messages failed to load (server busy, network drop), the
  page fell back to the welcome screen while a streaming answer rendered under
  it. The welcome now hides as soon as the conversation shows anything, and an
  existing chat whose history fails to load says so at the top with a
  **Retry** button; it also retries by itself after each answer finishes. A
  reload during a server hiccup no longer says the conversation may have been
  deleted.
