### Internal
- The hourly post-merge run no longer fails on a green `main`: it creates the directory for its state file before writing it, so the state carries over between runs.
