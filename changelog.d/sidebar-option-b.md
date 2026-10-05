### Changed
- **The sidebar is reorganized around what you do most.** New chat, Search,
  Artifacts, Agents and Library now sit at the top, followed by one **Chats**
  list: pinned conversations first (past five they scroll on their own, so
  recent ones stay in view), then up to eight recent ones, with a **View all**
  link to the full list. Admin, Help, the
  onboarding row and your account stay at the bottom. "Take Agnes to your
  tools" moved from a sidebar row into the **Help** menu.
- **Admin is now a mode of the sidebar instead of a second column.** Choosing
  **Admin** swaps the sidebar's contents for the admin sections, with
  **Exit admin** at the top to return to the page you came from, so admin
  pages get their full width back. Opening one admin section closes the
  others, so the section you are in never scrolls out of view. **API docs** at the foot of the admin
  menu opens a small menu, and its guides open in a new tab so you stay in
  admin. Instances using the top-bar layout keep the admin column.
- **The collapsed sidebar stays collapsed.** Pointing at it no longer slides
  the full sidebar out over the page. Pointing at an icon shows its name
  instead, and an admin section opens its pages in a small menu beside the
  icons. The Chats icon shows a dot when a conversation is waiting for you,
  and the counts on Agents and the setup row say what they count ("2
  schedules need you", "2 steps left"). Collapsing is one choice for the whole product, so switching between
  the app and admin no longer changes the sidebar's width, and the shortcut
  (`Ctrl+\`, `Cmd+\` on a Mac) works while you are typing in a chat.

- **On phones and tablets the navigation bar is one slim row.** It shows
  New chat, Search, Admin (for admins) and the menu button. Help, the setup checklist and your
  account moved into the menu, so the bar no longer takes a fifth of a phone
  screen.
- The Library's **Artifacts** group is now called **Files**, so it is no
  longer confused with published Artifacts.

### Added
- **Search everything from one place.** The **Search** row in the sidebar, or
  Ctrl+K (Cmd+K on a Mac) on any page, finds pages, conversations, artifacts,
  agents, Library items, and tables, metrics and documents, and admins also
  find every admin page. When the text reads like a question, the first result
  asks Agnes in a new chat. It replaces the sidebar's inline search box and
  the conversation-only Ctrl+K palette on the chat page.

### Fixed
- **Publish apps** shows in the admin menu again when hosted data apps are
  enabled; the row's visibility flag was never passed to the menu.
- **Memory mining** can be found again: its only link was an admin command
  palette that no longer opened, and it is now in Search.
