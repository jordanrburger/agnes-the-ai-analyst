### Added
- **An artifact watch agent can send its answer to Google Chat.** Pick Google Chat under
  *Where your agent's answer goes* on `/me/artifact-watches`, or pass `deliver_to: google_chat`
  (`agnes artifact channel add --deliver-to google_chat`, the `artifact_watch_channel_add` MCP tool).
  It is offered while the `google_chat_notifications` switch is on and says why it can't be picked
  when Google Chat is not set up, turned off in your settings or can't reach you.

### Fixed
- **A paused URL watch says why it failed.** The watches page now shows the receiver's HTTP status
  (for example "the receiver answered HTTP 302; redirects are not followed") instead of "the
  receiver did not answer 2xx". Redirects are still not followed.
