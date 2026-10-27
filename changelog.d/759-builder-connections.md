### Changed

- **The agent builder now answers "connect Slack to my agent" correctly.** It says it cannot attach connections from chat and points to Capabilities, then "Add a plugin, skill or connection", in the Configuration panel.
- **The chat footer says a connection is missing for you, not for everyone.** When your organization has the connection but you haven't connected your own account, it reads "Slack isn't connected for you · Connect"; for a sign-in connection the link goes straight to that connection's sign-in.

### Fixed

- **Attaching a screenshot in the agent builder no longer hangs when the chat session does not open.** After 20 seconds it shows "Couldn't attach the image. Try again."
