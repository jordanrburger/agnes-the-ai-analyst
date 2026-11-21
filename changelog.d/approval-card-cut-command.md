### Fixed
- **An approval card says when it shows only the beginning of a command.** A command or tool
  call longer than 2,000 characters reaches the card cut, and allowing it still runs all of it.
  The card used to present the cut text as the whole command: a long `agnes query …` followed
  by anything else read "Look up data?" with "Nothing is changed.", and a delete past the cut
  raised no warning. The `approval_request` frame (and `APPROVAL_REQUEST` on the agent API) now
  carries `command_cut: true` for such a call. The web card then warns in words, shows the part
  it has without opening Details, never titles the command with the agent's own description or
  promises that nothing changes, and does not offer "Allow for this chat". A Slack or Teams
  message that quotes a waiting command says when it shows only its beginning.
