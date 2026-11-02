### Fixed
- **Turning "Incremental answer rendering" off in `/admin/server-config`
  works again.** `features.chat_stream_block_sealing` had no effect since the
  React chat: off now paints each streaming answer whole, as before.
