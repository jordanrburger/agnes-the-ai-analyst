### Changed
- **The sidebar is reorganized around what you do most.** New chat, Search,
  Artifacts, Agents and Library now sit at the top, followed by one **Chats**
  list of up to ten conversations, pinned ones first and recent ones after
  them, with **View all** for the rest. Admin, Help, the
  onboarding row and your account stay at the bottom. "Take Agnes to your
  tools" moved from a sidebar row into the **Help** menu.
- **Admin is now a mode of the sidebar instead of a second column.** Choosing
  **Admin** swaps the sidebar's contents for the admin sections, with
  **Exit admin** at the top to return to the page you came from, so admin
  pages get their full width back. Opening one admin section closes the
  others, so the section you are in never scrolls out of view. **API docs** at the foot of the admin
  menu opens a small menu, and its guides open in a new tab so you stay in
  admin. The admin sidebar always stays at full width, since its sections
  hold pages of their own. Instances using the top-bar layout keep the admin
  column.
- **The collapsed sidebar stays collapsed.** Pointing at it no longer slides
  the full sidebar out over the page. Pointing at an icon shows its name
  instead. The Chats icon shows a dot when a conversation is waiting for you,
  and the counts on Agents and the setup row say what they count ("2
  schedules need you", "2 steps left"). The shortcut (`Ctrl+\`, `Cmd+\` on a
  Mac) works while you are typing in a chat.

- **On phones and tablets the navigation bar is one slim row.** It shows
  New chat, Search, Admin (for admins) and the menu button. Help, the setup checklist and your
  account moved into the menu, so the bar no longer takes a fifth of a phone
  screen.
- The Library's **Artifacts** group is now called **Files**, so it is no
  longer confused with published Artifacts.
- Your account at the foot of the sidebar no longer carries an **Admin**
  badge, so your full name fits. The account menu still says you are an
  admin.

### Added
- **Search everything from one place.** The **Search** row in the sidebar, or
  Ctrl+K (Cmd+K on a Mac) on any page, finds pages, conversations, artifacts,
  agents, Library items, and tables, metrics and documents, and admins also
  find every admin page. The top row always offers to ask Agnes the typed text
  in a new chat, and Enter picks it when the text reads like a question and
  nothing matches by name. Before you type, it suggests questions about the
  page you are on, such as how agents work on Agents or how to share an
  artifact on Artifacts, and admin checks in admin mode. It replaces the
  sidebar's inline search box and the conversation-only Ctrl+K palette on the
  chat page.

### Fixed
- An open chat no longer shows as a blank page on phones and tablets.
- **Publish apps** shows in the admin menu again when hosted data apps are
  enabled; the row's visibility flag was never passed to the menu.
- **Memory mining** can be found again: its only link was an admin command
  palette that no longer opened, and it is now in Search.
