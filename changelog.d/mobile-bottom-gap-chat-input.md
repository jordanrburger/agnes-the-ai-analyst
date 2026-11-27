### Fixed
- **Chat on a phone no longer leaves an empty band under the message box.** The
  chat, the list-and-detail pages (Agents, Inbox) and the artifact editors take
  their height from the screen the browser actually shows (`100dvh`) instead of
  a one-off reading of the window height, which iOS Safari reported short on
  the iPhone Duo's inner screen.
