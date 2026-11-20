### Changed
- **The chat no longer states a guess as a fact or saves one.** When it could not check something, such
  as whether a system has an API or the name of a table, it says so and gives it as an assumption, and it
  asks the person to confirm an inferred value before saving it in an app's settings or secrets, a
  workflow, an agent's settings or a connection. The rule also applies on instances with a custom workspace
  prompt. The app-building instructions now send a person in the
  web chat to the app page's Environment section to add a secret, instead of to the CLI.
