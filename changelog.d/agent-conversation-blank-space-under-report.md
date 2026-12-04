### Fixed
- **An agent conversation opens at its latest message again, with no blank
  space under it.** A long run report with links that open a new tab made the
  conversation hundreds of pixels taller than its messages, so on a phone the
  messages were off screen until you scrolled up. A collapsed run report, and
  a collapsed "Read more" text, now clip the hidden "opens in a new tab" text
  of their links.
- **The links you can see in a collapsed run report open again.** The whole
  collapsed report ignored clicks; now reaching a link under its fade with the
  keyboard opens the full report and keeps that link in view.
- **The Agents page keeps the agent list beside the conversation on an iPhone
  Duo held sideways.** The list disappeared and came back as Safari showed and
  hid its bar; whether the list and the conversation take turns now follows
  the size of the screen, not the height of the window.
- **The message box stays whole on a phone held sideways with Safari's bars
  showing**; its bottom row was cut off because the space kept for the
  conversation above it did not shrink with the screen.
- **The ↗ of a link in a chat answer or report stays with the link's last
  word** instead of wrapping alone to the next line.
- **An agent's backup can be picked when agent topics are off.** The picker
  searched the agent's contacts, which need topics, and failed; it now
  searches people in the directory there.
- **The agent panel no longer asks for team channels, voice calls or contacts
  when those features are off**, so it stops producing failed requests in the
  browser on such instances.
- **Buttons beside a section title, such as Add under Works with, take a click
  anywhere in a 24 px tall area**, not only on their text.

### Internal
- The data app code editor tests pass on Node 25: they read the commit form
  the app sends instead of re-parsing it, which Node 25 refuses under jsdom.
