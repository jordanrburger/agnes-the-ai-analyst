### Fixed
- **Opening an agent or a chat makes fewer failing requests.** When an agent
  has no conversation with you yet, the page no longer asks a second, older
  endpoint the same question, and opening an ordinary chat no longer asks
  whether it is an agent topic before the chat list has loaded. Both showed up
  as 404s in the browser console on every Agents page and demo chat.
