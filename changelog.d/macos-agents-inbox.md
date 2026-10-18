### Added
- **Your agents and their topics in the macOS app's sidebar.** An Agents
  section above Chats lists your main conversation with each agent, your
  personal agent first. An agent with something new reads in bold with a dot,
  and so does each unread topic under it. Open an agent to continue its main
  conversation, open a topic to continue that topic, start a topic with "+",
  rename or close one from its menu, and reopen a closed one from All topics.
  A conversation is marked read only up to the last reply you actually saw,
  and only while the window is in front.
- **A native Inbox in the macOS app.** The Inbox row now opens a page with
  Needs you and Updates tabs and their counts, grouped by kind like the web,
  with what happened, why you got it and when. Opening an item marks it read
  and shows its details; Open takes you to the conversation in the app when it
  is one, otherwise to the page in your browser. Mark all read never marks
  anything as handled: work that waits on you stays until it is done. The
  sidebar badge counts what needs you and shows a dot for unread updates.
- **Approvals and questions in macOS chat.** When an agent asks for your OK or
  asks a question mid-answer, the card appears in the conversation: allow,
  allow for this session or deny an approval, pick an option or type your own
  answer, or dismiss the question. The card shows when it was answered, timed
  out or closed, also when it was answered on another device.
- **Standing instructions on the macOS Agents page.** An agent's Details sheet
  lists your standing instructions for it and lets you add, edit and remove
  them and undo the last change. Schedules and runs open on the web.
- **Load earlier messages in long macOS conversations.**

### Changed
- **Chat on the macOS Agents page continues your main conversation with the
  agent** instead of starting a new one.
- **Older Agnes CLIs keep working in the macOS app.** The Agents section, the
  Inbox and standing instructions each show "Update the Agnes CLI" when the
  installed CLI does not have their commands yet; the app checks once per CLI
  binary.
