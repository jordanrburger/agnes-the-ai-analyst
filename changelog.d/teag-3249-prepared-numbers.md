### Added
- **Keep my numbers ready for reports where each reader sees their own data.**
  A reader switches it on in their own browser; Agnes then keeps that reader's
  numbers encrypted for at most 72 hours, shows them first when the report
  opens (also right after a restart), and computes them again each working-day
  morning with the reader's own sign-in. Nobody else, admins and the author
  included, can read them; changing the report's queries, data mode or sign-in
  asks the reader to confirm again. The person's list is at
  `/me/prepared-numbers`. Behind the rollout switch `artifact_prepared_numbers`
  (off by default, Postgres only, needs `AGNES_VAULT_KEY`); the morning window
  is `artifacts.prepared_numbers.*`. See
  [Keep my numbers ready](/documentation/artifacts#keep-my-numbers-ready).
