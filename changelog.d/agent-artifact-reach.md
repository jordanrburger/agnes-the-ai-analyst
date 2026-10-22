### Added
- **Agents read and comment on the artifacts their owner can reach.** Behind the
  `features.agent_artifact_reach` switch (off by default), an agent profile no longer
  gets "not found" on an artifact its owner owns, was shared with, or that everyone on
  the instance can see. It can read it and comment after approval where comments are
  open; a shared agent run by someone else only reaches what both people can open and
  comments under that person's name, agents in Slack and team channels still reach no
  artifacts, and it never edits or publishes on an artifact it did not publish itself.
- **Agents ask before writing to an artifact from the command line.** `agnes artifact
  comment`, `update`, `share` and the other writing subcommands now need confirmation
  in the sandbox, like data-app and access changes already do. Comment text returned to
  an agent is marked as untrusted content.
