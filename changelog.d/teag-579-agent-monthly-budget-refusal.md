### Fixed
- **An agent over its monthly token budget now fails at once and says why.** On the
  kai engine a run of such an agent waited about two minutes and then failed as a
  generic engine error with "Try again". It now fails before the engine is called
  with `budget_exhausted` (the responses API's `502` code, the job error and the
  run's `error_code` and `end_reason`), and points the owner to the monthly token
  cap. The broker's monthly-budget refusal also carries `x-should-retry: false`, and
  a refusal in the middle of a run is named the same way (TEAG-579).
