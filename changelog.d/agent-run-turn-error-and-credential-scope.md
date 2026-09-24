### Added
- **The `/agents` builder can now add an MCP source to an agent's connection
  scope.** Credentials → **Connections in scope** toggles a source in or out
  without a CLI round trip; it reads the agent's current scope and writes it
  back with only that one item changed, so nothing else granted (plugins,
  tables, data packages, collections, memory domains, Slack channel
  bindings) is touched. Owner-only, and inert while `connections_mode` is
  `all`. In-scope sources always list first; past 5 sources a name filter
  (the same search row as Unattended approvals, with a live "N of M" count)
  narrows the whole list and survives a toggle's re-render.
- **Unattended approvals' ~80-tool Agnes list is grouped, searchable and
  paged instead of one flat list.** MCP-source groups are unchanged; the
  Agnes tools that follow now open with an "Approved" summary of every
  currently-approved key (tool/source/Agnes), a name filter, and the rest
  bucketed into collapsible areas (Agents, Semantic layer & metrics, Issues,
  Library/store/skills, Stack, Other) shown 10 at a time with "Show more".

### Fixed
- **A background agent run whose turn ended on an error is now `failed`, not
  `succeeded`.** A scheduled or triggered run whose engine refused the turn
  (or whose runner crashed, or hit a budget cap) finished its job normally
  with no answer, and the run history showed an empty success; it now shows
  `failed` with the error's kind and message. A synchronous
  `POST /api/v1/agents/{slug}/responses` for such a turn now answers
  `502 {code, message, session_id, usage}` instead of a `200` with an empty
  `answer`.
- **An unattended approval for an Agnes tool is refused unless the tool is
  offered on this instance.** An admin-only tool, or one hidden because its
  feature is off, can no longer be stored as `agnes:<name>` and start
  auto-allowing calls the day the feature is enabled.
- **The `/agents` builder's Credentials section offers only MCP sources in
  the agent's connection scope.** A source outside it could only be refused
  on save; the picker now says how many were left out and why, and the
  refusal no longer points at the Capabilities section, which cannot change
  an agent's connections.
- **The `/agents` builder's Unattended approvals and Connections in scope
  keep keyboard focus and unsaved edits.** Pressing Enter/Space on a group
  header, an approval toggle, "Show more" or "+ Add to scope" re-rendered
  the panel and dropped focus to the top of the page; focus now stays on the
  control (or moves to the first row "Show more" revealed). Adding or
  removing a connection no longer discards approval toggles that have not
  been saved, and two quick connection edits can no longer repaint the
  second source as out of scope when the first edit's reload answers last.
  The Agnes-tools search now uses the builder's own search row (with a live
  "N of M" count) and "Show more" is a regular small button.
