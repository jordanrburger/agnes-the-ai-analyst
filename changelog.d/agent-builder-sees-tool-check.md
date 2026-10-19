### Fixed
- **The agent builder now sees the same tool check as the configuration panel.**
  Asked to "fix those errors", the builder used to guess, because the Works /
  Not available rows beside the panel never reached its context and the tools
  it can call refuse to inspect any agent but the one running them. The owner's
  tool check (each tool, its reason and its remedy) is now part of the builder's
  session context and of the one-shot turn, with the rule that those reasons
  come from grants and connection settings and are repeated, not worked around.

### Added
- **A screenshot can be pasted or dropped into the agent builder.** When the
  builder runs as a chat, a PNG, JPEG, GIF or WebP up to 640 KB is uploaded
  into the builder's conversation the way the chat page does it and the
  assistant opens it before answering, so an owner can show it the panel or an
  error instead of describing it. Without the chat engine the builder says a
  screenshot cannot be read there, instead of advising to paste it into the
  message.
