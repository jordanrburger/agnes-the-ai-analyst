### Changed

- `/home` is now a React page: the welcome, the agent picker with its setup prompt (now with a search box and the agent it is set up for named above the prompt), the step-by-step setup, the first-session walkthrough, the four places to use the workspace and the workspace links all keep working. The previous page stays at `/_legacy/home` for a while. The release smoke check reads the page copy from `/_legacy/home` and checks that `/home` serves the React shell.
