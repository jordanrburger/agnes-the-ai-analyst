### Added
- **Resolve what needs you right in the Inbox, behind the `agents_inbox_next` switch (#5324,
  off by default).** Access requests have Approve and Decline on the row (or `a` / `d`),
  agent questions open a small answer box, a failed task has Retry, and an agent that
  needs you gets its one-click fix (Retry, Allow tool, Sign in again) plus Done, each with
  Undo for five seconds that keeps running if you leave the Inbox. A fix clears only the
  run it fixed, never another question or failure on the same schedule. The Inbox lists
  agents and admin checks that need you, and the sidebar's Inbox count includes them,
  with or without the new look (`GET /api/notifications/unread-count` returns
  `agents_need_you` and `admin_signals` while the switch is on). `j` and `k` move between rows and Enter acts only on a focused row.
- **A Today digest of your agents** on the Agents list and above the Inbox's agents, with
  the same one-click fixes, served by `GET /api/v1/agent-runs/recent` (404 while the
  switch is off). A conversation's run card offers Allow tool and Sign in again.

### Changed
- **In the new look, the agents list is calmer and templates live in New agent.** Rows
  are one line with the bot and one status mark; New agent lists every template with
  search and a category filter, and your own templates can be edited, shared or deleted
  there. An empty Agents list offers Ask Agnes to set one up. A conversation opens on its
  latest run.
- **In the new look, Inbox rows share one layout** and move their actions under the title
  when the list is narrow. The classic look keeps its Inbox rows, Load more button, agent
  avatars, topic lines, conversation opening and side-panel width.
- **Store item names in Inbox titles read as names for everyone.** A slug like `my-skill`
  shows as "My skill", with acronyms intact.

### Fixed
- **An agent or headless turn that stops on an error now reports that error** (its kind and
  message) instead of a generic "interrupted", for everyone.

### Internal
- The status-glyph guard also catches icon names without the `Icon` suffix, now that the
  Inbox list draws its states with `StatusMark`.
