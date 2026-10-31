### Fixed
- **The agent builder no longer logs a failed request while chat channels are off.** It asked
  for the agent's Team channels setting on every open and hid the section on the `404
  chat_channels_disabled` answer; the builder page context now carries the `chat_channels`
  switch and the section, and its request, appear only when it is on (TEAG-1126).
