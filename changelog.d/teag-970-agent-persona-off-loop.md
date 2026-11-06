### Fixed
- **An agent conversation's first turn no longer stalls other users.** The
  agent's tool check and profile (seconds for an agent with many connected
  tools) now run off the request loop, so other pages keep answering while a
  conversation starts.
