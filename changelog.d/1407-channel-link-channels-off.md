### Fixed
- **A channel link no longer calls the channel API while channels are switched
  off.** Opening `/chat?channel=<id>` or `/chat?channel_thread=<id>` with
  `chat_channels` off shows the "Channels are switched off on this instance."
  view without sending the channel requests, so the browser console stays free
  of 404 errors. A thread link now shows that view instead of "Could not load
  this channel. Try again."
