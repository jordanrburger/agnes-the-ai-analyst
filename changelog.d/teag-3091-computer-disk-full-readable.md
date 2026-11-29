### Fixed
- **A full disk on the host that holds computers now says so in the chat.**
  Before, every conversation on a computer crashed at start with "A problem
  was reported" and `subprocess_crashed`, and its runner was started three
  times in a row. Now the conversation says "Your computer could not start:
  the disk that holds computers is full" and asks you to tell an admin, and a
  start is refused before the runner is launched while the pool has under
  0.5 GiB free.
