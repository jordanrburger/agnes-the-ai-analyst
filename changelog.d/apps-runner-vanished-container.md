### Fixed
- **A chat no longer fails to start when another chat frees a sandbox at the same moment.** On a full
  sandbox host, the runner's capacity and memory checks now skip a container that is removed while
  they count, instead of failing the new chat with "docker_error: No such container".
