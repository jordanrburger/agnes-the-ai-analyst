### Added
- **The macOS app has a colourful app icon and an Appearance setting.** The
  bundle built by `scripts/build-app.sh` now carries the Agnes orb as its Dock
  and Finder icon, and Settings offers System, Light and Dark.
- **Expert mode in the macOS app.** The switch formerly called "Show developer
  tools" is now Expert mode (off by default). When on, the sidebar gains an
  Expert section that opens Expert tools: a log of every Agnes CLI call
  (redacted before anything is kept, cleared on sign-out), the environment the
  app runs against with each capability shown as on, off or unknown, the chat
  protocol inspector and the one-shot runner (labelled as a real, potentially
  billable agent run), and a "Copy diagnostics" report that carries no
  prompts, replies, file names or tokens. Expert tools only read, except the
  one-shot runner, which starts a real agent run.

### Changed
- **The macOS app looks like the web app.** It uses the web's paper colours in
  light mode and its navy palette in dark mode, the system font, and a sidebar
  in the web's order: New chat, Inbox, Artifacts, Agents, Library, then Apps
  and Wallet when your account has them, with your chats below. Inbox,
  Artifacts, Apps and Wallet open in your browser for now and are marked so.
  The account menu lists Profile, My connections, What Agnes remembers, My
  watches, Your artifact agent, My reports, Activity, Documentation, What's
  new, Take Agnes to your tools, Settings and Sign out. Chat matches the web
  too: a greeting, the orb and suggested questions (with where each comes
  from) on a new chat, replies as plain text in a centred column, your
  messages in a bubble on the right, a turn's tool calls folded into one
  "N steps" line, an answer's sources as chips and its assumptions in a
  collapsible row, and a one-line composer that grows as you type, with the
  agent picker beside "+" and a round send button. Agent cards show the agent's
  initials and its status in the web's words.
- **The macOS app keeps working against older servers.** A capability the
  server does not report yet is treated as unknown, never as off: a sidebar
  entry that opens in the browser stays visible, and a native page falls back
  to its web page.

### Fixed
- **Leaving a page in the macOS app while it loads no longer shows "Agnes CLI
  exited with status 2".** Library, Agents, Chats, chat suggestions and search
  now finish a load you started even when you navigate away, share one load
  when the same list is requested twice, and ignore a cancelled load instead
  of reporting it as an error.
- **A new chat in the macOS app no longer says "No default agent is available
  yet" while your agents are still loading.** The first message or suggestion
  waits for the agent list instead, and the app loads its lists side by side
  rather than one after another, so the sidebar and pages fill in sooner.
