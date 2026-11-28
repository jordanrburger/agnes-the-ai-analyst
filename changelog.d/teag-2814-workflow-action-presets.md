### Added
- **Workflows can read a Slack channel.** A new action, Read Slack messages (`slack.read_messages`), returns the
  latest 100 messages of a channel, or only those posted since a time such as the previous successful run, as one
  text to pass to an agent step or quote in a message. Slack messages count as content from outside, so the
  workflow's outside writes need a person's approval, and the owner confirms at activation where the messages may
  be passed on. See [Workflows](/documentation/workflows).

### Internal
- **Named actions over a connection's tool are now presets.** One reviewed YAML file per action in
  `src/workflows/presets/` generates its contract, and one executor runs every preset: it maps the inputs to the
  tool's arguments, adds fixed ones, refuses forbidden ones and reads the reply with dotted paths, one list,
  renames and defaults only. `linear.read_issues` moved over with its contract fingerprint unchanged, so active
  workflows pinned to it keep running.
