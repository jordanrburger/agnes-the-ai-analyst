### Changed

- `/setup` (install the CLI on this machine) is now a React page: the setup-script copy button, its preview, the install and profile commands, the token steps and the manual install all keep working, each command with its own copy button. The previous page stays at `/_legacy/setup` for a while. The page now opens without the app sidebar for a signed-in user, like the other pages a signed-out visitor can reach. Its data comes from the new public `GET /api/setup/install`, which returns the setup script only to a signed-in caller.
