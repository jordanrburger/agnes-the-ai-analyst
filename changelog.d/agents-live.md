### Changed
- **The Agents page is new.** Your agents sit in a list beside the one you
  open, with views All, Needs you, Scheduled and Templates, Filter › Owner and
  Display options; on a phone they take turns. Each agent is one ongoing
  conversation with its runs as cards inside it and a side panel with Runs,
  Files and About. Schedules live in the agent's panel and in the Scheduled
  view; `/agents/schedules` redirects there. The builder moved to
  `/agents/build`, and the previous page stays at `/_legacy/agents`.
- **Agnes is the chat; the Agents page lists only the agents people made.**
  `/chat?agent=<agent>` and links to an agent's conversation open it on the
  Agents page, and the rail's Chats list and `/chats` show only plain chats.
  With no agents yet, the page explains what agents are and offers templates.
- **New agent is one window**: describe the job and Build it, pick a template,
  or Start blank. A new agent is stored only when you first save it, and its
  state is Draft or Ready.
- **One status per agent everywhere** (Needs you, Failed, Running too long,
  Running) with one mark and one colour each. A scheduled run stuck for over
  an hour counts as needing you, and agent run alerts show on the Agents page
  and its rail badge instead of the Inbox.
- **Every agent has its own avatar**, wherever it appears, and Agnes has a new
  orb whose liquid moves while it thinks, works or needs you.
- **Agent templates left the Library.** They live in the Agents page's
  Templates view; `/library?section=agent`, `/skills?type=agent` and
  `/agents/templates` open it.

### Removed
- **BREAKING:** The Library no longer lists agent templates, and `agnes library
  show|add|remove` no longer accept the `agent_template` kind.
