### Fixed
- **Agents on a Computer work on the Copilot chat engine.** The Computer image
  now carries the Copilot runtime the chat sandbox already had, so a
  conversation that runs in a Computer no longer stops seconds after it starts
  when `chat.harness` is `copilot`. A fleet host rebuilds the image on its own
  after the upgrade; restart a running Computer to pick it up.
