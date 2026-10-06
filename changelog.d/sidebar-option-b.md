### Changed
- **The sidebar is reorganized around what you do most.** New chat, Search,
  Artifacts, Agents and Library now sit at the top, followed by one **Chats**
  list of up to twenty conversations, pinned ones first and recent ones after
  them, with **View all** for the rest. The **Chats** heading folds the list
  away and remembers it; while it is folded, a dot beside the heading still
  shows when a conversation needs you. With a mouse, **View all** appears when
  you point at the heading; on touch screens it is always shown. Admin, Help, the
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
  Mac) works while you are typing in a chat. The names shown for Search, New
  chat and the expand button include their keyboard shortcuts, and the Chats
  menu opens straight onto your conversations instead of repeating New chat.
- **Conversation rows are plain titles.** The generic agent icon is gone from
  every row, so titles have room to be read; a chat with a named agent still
  shows that agent's initials. A thin line separates pinned chats from recent
  ones.

- **On phones and tablets the navigation bar is one slim row.** It shows
  New chat, Search and the menu button. Help, the setup checklist and your
  account moved into the menu, so the bar no longer takes a fifth of a phone
  screen. The menu opens as a panel over the page, one destination per line,
  and closes with its X, Escape or a tap outside it.
- **Logout is the last item in the account menu**, below the theme switcher,
  so changing the theme is no longer one row away from signing out.
- **Search results only label their kind where the group does not.** Rows
  under Chats, Agents, Artifacts, Recent chats and Go to no longer repeat
  "Chat", "Agent" or "Page" on every line.
- **The admin overview no longer repeats its setup checklist in the
  navigation.** "Finish setup" is left out on the overview, where the full
  checklist is the page itself, and Help's "Show setup steps" opens that
  checklist there.
- The Library's **Artifacts** group is now called **Files**, so it is no
  longer confused with published Artifacts.
- **Your account is one quiet line.** The account at the foot of the
  sidebar shows a smaller avatar and your name, without the email or an
  **Admin** badge; the account menu still shows both. **Help** is now the
  **?** button at the end of that line instead of a row of its own, and sits
  above your avatar when the sidebar is collapsed. The account menu opens
  above your name, across the sidebar, and lists **My reports** too when
  issue reporting is on.
- **Admin is also the first item of the account menu**, and on phones and
  tablets it lives in the open menu instead of the bar. The account menu is
  grouped (Admin; your profile and connections; your activity, watches and
  reports; theme; Logout) and every item, like every Help item, has an icon.
  The Admin row uses a gauge icon, so it no longer looks like a settings cog.
- **A denser sidebar.** Rows are 30px instead of 34px with tighter spacing,
  so more conversations fit before the list scrolls; phones keep the larger
  rows. Library has a bookshelf icon so it no longer looks like Artifacts,
  and in admin mode Data and Activity have icons that say what they are.
- **Notifications is a bell beside your account** instead of a row in the
  list: it sits between your name and **?**, carries the unread count, and
  tops the stack above **?** and your avatar when the sidebar is collapsed.
  On phones and tablets a dot on the menu button shows there is something
  unread.
- **Search sits beside the collapse button** at the top of the sidebar, in
  admin mode too. The collapsed sidebar keeps it under New chat, and the
  phone menu shows it next to its close button.

### Added
- **Start a new chat from the keyboard.** `Ctrl+Shift+O` (`Shift+Cmd+O` on a
  Mac) starts a new chat from any page, including while you are typing.
- **Keyboard shortcuts in the Help menu** lists the shortcuts for Search, a
  new chat, collapsing the navigation and opening Help.
- **Admin pages show what is waiting for a decision.** In admin mode, a page
  with items waiting for an admin, such as Submissions or Corporate memory,
  shows how many, and a closed section shows the total of its pages. The
  numbers are the same "Needs you" counts as the admin overview.
- **Search everything from one place.** **Search** in the sidebar, or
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
- Pinning, renaming or archiving a chat from the sidebar while **Chats** is
  open now updates that page's list too, instead of only after a reload.
- After pinning, renaming or archiving from a chat's ⋮ menu, keyboard focus
  returns to that chat's menu button (or the **Chats** heading when the chat
  left the list) instead of being lost.
- On phones and tablets the top bar stays on screen while the page scrolls,
  and **Admin** stays in view in the open menu under a long chat list.
- While an admin views a page as someone else, the banner no longer covers
  the top of the sidebar.
- The menu button on phones and tablets now opens for people without chat
  access; it did nothing for them, and Help and the account were inside it.
- An open chat no longer shows as a blank page on phones and tablets.
- **Publish apps** shows in the admin menu again when hosted data apps are
  enabled; the row's visibility flag was never passed to the menu.
- **Memory mining** can be found again: its only link was an admin command
  palette that no longer opened, and it is now in Search.
