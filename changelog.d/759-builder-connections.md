### Changed

- **The agent builder now answers "connect Slack to my agent" correctly.** It says it cannot attach connections from chat and points to Capabilities, then "Add a plugin, skill or connection", in the Configuration panel.
- **The chat footer asks for your sign-in when your organization already has the connection.** It reads "Slack needs your sign-in" with a Sign in link that goes straight to that connection's authorization.

### Fixed

- **Attaching a screenshot in the agent builder no longer hangs when the chat session does not open.** After 20 seconds it shows "Couldn't attach the image. Try again."
