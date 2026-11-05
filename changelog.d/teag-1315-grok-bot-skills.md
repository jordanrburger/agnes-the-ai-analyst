### Added

- A **Grok Bot** tile under *Which agent are you using?* on Home, with a prompt that sets up a Grok Bot's own computer end to end: it installs the CLI, signs in with the one-time code, creates the workspace, downloads your data, copies the skills of your marketplace plugins into the Bot's skill folder, and schedules `agnes update` every 5 minutes. `agnes update` does the copy and keeps the skills current, removing the ones you lose access to. Off by default behind the `grok_bot_skills` switch; a page in the documentation describes the setup.
