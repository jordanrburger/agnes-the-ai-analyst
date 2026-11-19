### Fixed
- **Copilot conversations started through the API or in a Computer answer their
  first message.** An agent conversation on the Copilot engine no longer fails
  with an authentication error when its first model call arrives before Agnes
  has recorded the runtime as ready; Agnes now hands the message to the runtime
  only once that readiness is recorded.
