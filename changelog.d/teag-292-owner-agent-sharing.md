### Added

- **Owners can share their own agents from the Agents page.** "Share…" in a
  card's ⋮ menu, the sharing status in a card's footer, and the Share button in
  the builder header open the same dialog. It says that an admin approves each
  new group and that you'll be notified, that colleagues can chat with the agent
  and read how it's set up but can't change it, that it answers with your data
  access limited to what you attached, and warns when the agent is still a
  draft. For a new group the button reads "Send request". You can share only
  with groups you're in. Fixes TEAG-292.
- **One-line card footer on the Agents page.** Your own cards show the sharing
  status on the left ("Only you", "Shared · 2", "Shared · Everyone", "Waiting ·
  1", "Declined · 1", the worst state winning) and a real "Chat" button, or
  "Continue" for a draft, on the right. The status opens the Share dialog, and
  its tooltip lists the groups per state. Knowledge, tool and schedule counts
  now sit on a muted line above the footer and are hidden when all are zero.
- **The Share dialog shows groups an admin added** that you're not in, as
  locked rows ("Added by an admin · only an admin can remove it"), and says
  that an admin reviews each new group and that approval also covers later
  changes. `GET /api/sharing/agent/{id}` returns them as `locked_groups`.
- **`/agents?open=<id>&share=1` opens the Share dialog** on that agent.
- **New Requests tab on Content → Agents (`/admin/agents/requests`).** Each
  waiting request is one row: the agent and its owner, who would get it (people
  count and group), a plain "Why" line ("Keboola as Dana · 5 new", "Updates
  HubSpot deals as Hugo · 19 new", "Gets the agent · nothing new") and how long it has
  waited. Rows are grouped by severity (High, Review, Low, Blocked) by default.
  A Display menu groups by severity, date requested, agent, owner, shared with
  or none, and sorts oldest first, newest first or by most people; the choice
  is remembered in the browser. Search covers agent, owner and group; filters
  are Severity, Shared with, Agent owner and Waiting time.
- **A review drawer built around "what happens if I approve?".** The header
  names the agent, the severity and who asked ("High · Hugo Lindqvist wants to
  share it with Commercial Finance · 3 hours ago"), with the agent's role under
  it. One "If you approve" block lists who gets it (with the group's people),
  whose login each connection uses, what can change (write tools by name,
  "HubSpot · update deal stage") and, for open-ended requests, the scope. Below
  it, what's new for the group, grouped by type (Connections, Data,
  Collections, Memory, Skills) with logos and kind marks, risky items first; a
  package's "16 tables" opens the full list on hover or tap. A request that
  adds nothing new shows one "<Group> gets the agent" box ("nothing attached
  yet" or "no new data or connections"); a request whose
  owner is deactivated is Blocked, with Decline as the only action. Approving
  asks for confirmation with the same summary, and a High request also asks
  you to type "everyone" or the group's name. Both say that approval also
  covers changes the owner makes to the agent later. The Decline dialog opens
  with the reason field focused and Ctrl/Cmd+Enter submits it. A group's people
  count says "2 people besides Dana", since the owner isn't counted. After a
  decision the drawer moves to the agent's next request and says what happened
  in a strip at its top instead of a toast over the buttons. Opening a review writes
  `#request-<id>` into the URL so it can be shared.
- **Slack and Google BigQuery logos in the MCP catalog,** with a Google
  BigQuery catalog entry (`https://bigquery.googleapis.com/mcp`) next to the
  existing Slack one.
- **Agent side panel on Content → Agents:** what the agent can reach, a
  "Review request" link for each waiting request, who can use it and how each
  group was granted, and a history of every request, addition, approval,
  decline (with its reason), withdrawal and removal.
- **In-app notifications for sharing:** the owner is notified when an admin
  approves or declines, from the request, the Access page or the admin's own
  Share dialog. Email and Slack/Telegram still go out when configured.

### Changed

- **A decline reason stays with the owner until they act.** The declined group
  shows who declined it, when and why, with "Dismiss"; ticking it again asks
  again (`POST /api/sharing/agent/{id}/declines/seen` takes an optional
  `group_id`).
- The agent builder header ranks its actions: Save is the one primary button,
  Mark ready shows only while the agent is a draft, and Delete and Revert to
  draft moved into a "⋮" menu.
- Deleting an agent asks in the app's own dialog, names the groups that lose
  access, and says that waiting requests are withdrawn.
- Share dialog toasts and errors say what happened ("Finance can use it now.",
  "Request sent for Finance. You'll be notified.") instead of generic messages.
- The Submissions page and its nav entry say "agent templates" and point to
  Agents → Requests for share requests.
- The user docs for agents describe sharing from the Agents page and the
  approval step.

### Fixed

- A request to share an agent no longer waits in a queue no admin can see. It
  used to appear only on the Moderation & Trust page, which is off by default.
- Approving a request that went stale is refused with a reason, and the
  request stays pending so it can be declined: the agent was deleted, the asker
  no longer owns it, the owner is deactivated or gone, the group no longer
  exists, or the asker left the group (Everyone is exempt).
- Granting an agent to a group on the Access page (or with `agnes admin
  grant`) approves that group's waiting request; adds and removes from every
  path are recorded in the agent's history.
- Unticking a group that is still waiting withdraws the request; deleting an
  agent withdraws its waiting requests.
- The ⋮ menu on agent cards and in the builder always appears; it could be
  missing on a first load, leaving no way to delete an agent.
- Saving an agent no longer drops its sharing status until a reload.
- `/agents?open=<id>` for an agent that isn't yours sends an admin to that
  agent on Content → Agents, and tells anyone else "That agent isn't shared
  with you." instead of silently showing the list.
- Agent cards no longer show the generic robot mark when the page data loads
  before the agent-mark script.
- The onboarding tour no longer paints over the Share dialog.
- The admin home's agent-share count is exact.

### Internal

- `GET /api/admin/agents/{id}/share-preview?group_id=` (admin) returns what a
  group would get: typed items, whose login each connection uses, write tools,
  `severity` (`high`, `review`, `low`, `blocked`), `severity_reasons`, a `why`
  line and a structured `summary`; `all=1` lists every row of an open-ended
  area. `GET /api/admin/agents` pending requests carry the same `severity`,
  `why`, `new_count`, `total_count` and `memory_count`, rated by one function
  (`compute_severity`) so the list, the drawer and the dialog agree. "New" is
  identity-aware: a connection that would run with the owner's login counts as
  new even where the group already has it. Memory is counted on its own.
  `member_count` counts active members without the owner (new
  `list_active_member_ids_by_group` on both group-member repositories).
- `GET /api/admin/agents/{id}/sharing-history` (admin) returns the agent's
  sharing history.
- Migration `0242_share_requests_owner_seen` (Postgres only) adds
  `share_requests.owner_seen_at`. New audit action `agent.share_added`;
  `share_request.approved|rejected|withdrawn|acknowledged` and
  `agent.share_removed` are registered.
- **Fixes after acceptance testing.** Agent cards no longer flash robot icons
  on a cold load, the review drawer says "No one besides <owner>" instead of
  "0 people", `/agents?open=<id>` opens that agent's drawer on Content →
  Agents for admins, and admin-added groups sit with the groups that have
  access in the Share dialog.

### Fixed

- **Share requests review fixes.** Every waiting agent share request is now
  listed on the Requests page, not just the first 500. When the agent's
  reach can't be checked, the review shows "Couldn't check what this agent can
  reach" and offers no Approve. A selected connection the owner can no longer
  use isn't counted as new access. Granting an agent to a group on the Access
  page no longer approves a request that has gone stale (it is declined
  instead, and the requester is told). If closing the matching request fails,
  the grant stands and the request stays on the Requests page, where an admin
  can approve or decline it even though the group already holds the access.
