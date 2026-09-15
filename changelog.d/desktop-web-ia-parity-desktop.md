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

### Changed
- **Developer surfaces are hidden by default.** The one-shot runner, the chat
  protocol inspector and the command-surface list move behind a "Show developer
  tools" switch in Desktop settings (Cmd+,), off by default; turning it off
  during a one-shot run keeps that window until the run ends.

### Removed
- **The desktop's Marketplace screen.** Its rows are Library's Capabilities tab;
  `agnes marketplace` and `agnes my-stack` remain in the CLI for users.
