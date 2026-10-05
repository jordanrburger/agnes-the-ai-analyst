### Fixed
- **A chat sandbox that exits before the sidecar attaches to it is now
  detected as dead** instead of leaving the chat frozen with no error. Docker
  keeps an output attach open forever on a stopped container, so the
  gateway's `wait()` never returned and no `subprocess_crashed` error or
  respawn followed. The stream now ends once the container has stopped and its
  replayed output has been delivered.
