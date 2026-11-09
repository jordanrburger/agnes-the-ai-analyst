### Fixed
- **Teams shows that the bot is working right away, and shows only the
  answer.** The typing indicator starts as soon as the message arrives
  instead of after the conversation has started, which took several seconds
  on a first message. The reply no longer includes what the agent said to
  itself before its tool calls ("I'll start by reading…"), only the answer
  after the last tool, as in Slack.
