### Added
- **A team channel's posted answer can leave out the agent's "let me check" note.**
  With `features.channel_answer_scratch_filter_enabled` on, a single line of up
  to 120 characters that starts like an announcement ("Let me check", "I'll
  look at the data") and sits right before a tool call is left out of the
  answer posted to the channel; an answer that would be empty without it is
  posted unchanged. Off by default: the whole answer is posted.
