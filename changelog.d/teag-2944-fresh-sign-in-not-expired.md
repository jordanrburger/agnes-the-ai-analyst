### Fixed
- **Reconnecting a connection no longer ends in "Sign-in expired" right away.**
  When a service such as Gmail or Google Calendar refused a sign-in it had issued
  seconds earlier, Agnes marked the connection expired, so every Reconnect came
  back expired again. A refusal of a just-issued sign-in now leaves the
  connection as it is; a stale sign-in is still renewed, and one the service
  revoked still asks you to reconnect.
