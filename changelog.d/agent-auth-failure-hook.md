### Internal
- An agent working in this repository now stops and asks the person to sign in again as soon as a shell
  command fails on an expired or missing `gcloud`, `gh` or `agnes` login, instead of guessing from the
  code. A Claude Code and Codex hook (`scripts/dev/auth_failure_hook.py`) recognises the login errors and
  names the login command to run.
