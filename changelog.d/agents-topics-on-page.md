### Changed
- **Topics with an agent open on the Agents page**, next to the agent's
  panel, instead of in Chat. The menu under the agent's name in the
  conversation header switches between the main conversation and each open
  topic, starts a new topic, and renames or marks the open topic done. Links
  to a topic in Chat, including older notifications, open it on the Agents
  page.
- **The open agent's topics are listed under it on the Agents page**, with
  unread marks, New topic and the done topics, so switching between topics
  needs one click and every open topic is in view. Each topic row has a
  ⋯ menu on hover to rename it, mark it done or reopen it.
- **The sidebar's Agents section shows topics as a tree under each agent.**
  The "Your topics" header is gone; a folded agent shows how many open topics
  it has, and New topic stays on the agent's row.

### Fixed
- **Picking a run in the agent panel while a topic is open now opens the main
  conversation at that run**, instead of doing nothing. A run picked in the
  panel also stays in view when the conversation opens on a card that needs
  you.

### Internal
- `ListRow` takes `actionReveal="hover"`, which keeps a row's action out of
  sight until the row is hovered or focused (always shown on touch screens),
  and link rows take an `onClick`. Topic rows on the Agents page are built on
  it.
- **Back and Forward follow topic switches made from the conversation
  header**, a link to a topic you can't open lands in your own conversation
  with that agent with one message, done topics can be found and reopened from
  the header menu (also on phones), an empty topic always shows its own empty
  state, and clicking an agent or topic in the sidebar while on the Agents
  page switches in place instead of reloading the page.
- **The agent panel slides open and closed beside the conversation** instead
  of reloading the conversation. `SplitView` keeps its side column in place
  and takes `asideOpen` to slide it.
- **On a wide screen the conversation header names the open topic as plain
  text**, with Rename and Mark done in its ⋯ menu, since the list beside it
  already switches topics; the switcher menu stays where the list is hidden.
- **An empty topic shows the agent's avatar, the topic's name and one line
  about what a topic is**, without the greeting and the generic lines meant for
  a new chat.
- **Chats with Agnes in the sidebar no longer carry the Agnes icon.** Only a
  chat with a named agent shows that agent's mark, so it stands out.
