### Fixed
- **Turning Computers on no longer fails chats while the server sets them up.**
  New conversations stay in the docker sandbox until the computers runner
  answers with an image a new computer can start from, or a computer on the
  instance has already run; from then on conversations run in computers and a
  runner that goes away fails the turn as before.
