### Fixed
- **A scheduled run on the Copilot chat engine that hands work to another agent now shows Waiting and
  continues later, instead of ending as Failed with "A service it uses refused its access".** The
  broker marks its refusal of a yielded run's model call with `x-agnes-run-refusal: task_yielded`,
  and the Copilot engine reports it as `task_yielded`, as the Claude engine already did. A real
  authentication failure still ends the run as failed.
