### Added
- **Every published artifact gets a readable link.** Next to its reader link,
  an artifact now has a short address on Agnes's own host made of four random
  English words, for example `/a/brisk-otter-lunar-plaza`. It opens the artifact
  viewer for someone who can read it and the reader link for everyone else, and
  it reveals nothing about the content. A public artifact shows its title,
  summary and cover in WhatsApp, Slack and LinkedIn; any other shows a plain
  "Sign in to view" card. Share messages, watch digests and webhooks, the
  CLI and the MCP tools offer it (`share_url`, and
  `share_markdown` as a titled link for agents); `agnes artifact` commands and
  MCP tools accept it. Rotating the link issues new words, and words once used
  never return. Guessing is slowed down: 100 opens, then one every two seconds.
  See [Artifacts: the readable link](/documentation/artifacts).

### Changed
- **Copy link copies the artifact's title with its link.** In the artifact
  viewer and the Artifacts list, **Copy link** puts the readable link on the
  clipboard as the title linked to the address, so a calendar invite, a
  document, an email or Slack shows the title, while WhatsApp and other
  plain-text places get the bare address. **Copy address only** copies just the
  address. The Copy link in the reader's menu now copies the readable link too.
