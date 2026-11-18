### Fixed
- **A workflow agent step no longer fails at once on an instance with computers turned on.** A
  workflow step, and any other confined agent session, now runs in the Docker sandbox instead of
  the owner's computer. That sandbox is also where the step's own network rules are enforced.
  Before this, the step failed within seconds with `computers runner 409: session_exited`.
