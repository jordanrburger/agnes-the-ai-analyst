### Added
- **Agnes for macOS now has the web app's information architecture.** The rail
  carries New chat, Pinned and Recent conversations, View all chats, Library and
  Agents in the web's order and words; Library replaces the Marketplace screen
  with the web's tabs, sections, columns and structured access model; new Agents
  and Chats pages mirror the web's cards and row actions. Chat gains the web's
  empty state, suggestions, doors, Files drawer, Copy transcript, Copy and Ask
  again. See `docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md`.
- **Account controls in the desktop.** The user menu shows who the Agnes CLI is
  signed in as and offers Sign out and Sign in, both run through the CLI; an
  expired or missing credential now shows one "Sign in to Agnes" state instead
  of empty lists.
- **A shared vocabulary catalog.** `clients/shared/vocabulary.json` holds every
  chrome string the desktop and the web share, with the web location each is
  used at; the desktop's `Vocabulary.swift` is generated from it and a test
  fails on any user-facing literal in a view.
- **The desktop now stays in sync with the web.** Every screen refreshes on
  app foreground, on a 60-second timer while visible, and right after a local
  mutation; a conversation renamed or deleted on the web shows up in the
  desktop within one such refresh. Starting a turn on the web for a
  conversation the desktop has open is now refused there too, with
  "Agnes is answering this conversation elsewhere; wait for it to finish."
- **"Load more" paging for Library and Chats.** Both pages now surface the
  Agnes CLI's real `next_cursor` and fetch the next page on demand instead of
  silently capping at one page; the "Showing the first N…" disclosure stays
  up until the last page is loaded. Agents has no such control — its CLI
  command has no paging surface at all.

### Changed
- **Developer surfaces are hidden by default.** The one-shot runner, the chat
  protocol inspector and the command-surface list move behind a "Show developer
  tools" switch in Desktop settings (Cmd+,), off by default; turning it off
  during a one-shot run keeps that window until the run ends.

### Removed
- **The desktop's Marketplace screen.** Its rows are Library's Capabilities tab;
  `agnes marketplace` and `agnes my-stack` remain in the CLI for users.

### Fixed
- **Library detail, Library add/remove, search and the Files drawer now decode
  the Agnes CLI's real `--json` shapes.** `library show` reads the CLI's
  nested `{row, detail, access}` body; `library add`/`remove` unwrap the
  CLI's `{"row": ...}`; search decodes the CLI's flat
  `{query, results, retrieval}` and groups results locally for the popover,
  in the web's own group order and labels; `chat sessions files` reads the
  CLI's `files` array (`path`/`name`/`size_bytes`/`modified_at`) instead of
  an invented `items` shape.
- **Rail search works against the real Agnes CLI, and Library detail lists
  what it contains.** The desktop sent `agnes search <term> --limit N --json`,
  which the CLI rejects; it now sends the options first. A Library item's
  skills, agents, commands, MCP servers and tables were silently empty
  because the CLI returns them as objects; they now show.
- **Signing out or switching workspace clears the rail search.** The typed
  term, its results and a pending jump into Library no longer carry over to
  the next account, and a search still running at the switch is discarded.
- **A workspace change can no longer leak the previous chat into the next
  one.** Output the old chat process had already written — its session, a
  late answer, its exit — is discarded instead of reappearing in the rail,
  and a conversation switch still in progress at the switch is cancelled.
- **Library and Chats actions finish in the workspace that started them.**
  An add, remove or upload in Library, or a pin, rename, archive or delete
  on the Chats page, still running when the workspace changes no longer
  edits, reports errors into, or updates the rail of the next workspace; and
  clicking two Library items quickly always shows the one clicked last.
- **Typing a first message after "New chat" works.** Send was disabled on
  the new-chat screen because no conversation was open yet; it now opens
  your default agent and sends the message, as a suggestion does.
- **The chat's agent selector refills after a workspace change.** It stayed
  empty (and suggestions had no default agent) until the chat screen was
  reopened; every refresh now reloads it.
- **The Files drawer always shows the open conversation's files.** A slow
  listing could land after switching conversations and show the previous
  one's files, and a download could then fetch from the wrong conversation;
  the drawer now re-lists on every switch and downloads only from the
  conversation a file was listed for.
- **Quitting stops every Agnes CLI process the desktop started.** A Library
  listing, an upload or a sign-in still running at quit used to outlive the
  app; quitting now stops the refresh timer, refuses new CLI work and waits
  for each running child to exit.
- **"Load more" no longer gets stuck.** A refresh landing while Library or
  Chats was loading the next page left "Load more" disabled for the rest of
  the session.
