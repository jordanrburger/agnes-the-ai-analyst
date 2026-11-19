### Added
- **A unit opens in a panel, and the People views gain Operations and Coverage.**
  A unit in the person and agent panels now opens a unit panel beside the chart
  or the List instead of filtering: the unit's lead (derived from who reports
  outside it), its people and agents, the Responsibilities from everyone's Job
  Description, last week's agent questions with the median answer time, the
  coverage gaps (agents without a backup, Responsibilities without a backup,
  topics only one person holds) and what the unit owns that you may open, with
  **Filter by this unit**. **Operations** and **Coverage** sit next to Everyone,
  My unit, Leads and Agents on both tabs: Operations tints the people agents
  asked in the last 7 days by how many and says "12 questions this week" on
  the card; Coverage marks the gaps and says why on the card. `agnes directory
  unit`, `agnes directory search --view`, `agnes directory reporting-lines
  --highlight` and the `directory_unit`, `directory_search` and
  `directory_reporting_lines` MCP tools carry the same. See People in the user
  docs.

### Fixed
- **Unit panel and lenses.** An agent session sees only the owned items its own authority reaches;
  a unit an agent leads opens its panel; a handed-over question still counts for the people first
  asked; Operations counts deactivated recipients on the chart as the List does; a unit's data
  apps are read past the first 1,000; the List shows the question count and the gap reason on
  Operations and Coverage rows; long lists in the panel have a quick filter and counts follow
  the viewer's locale.
- **Agent-led units and unit Responsibilities.** An agent session opens the agent-led units it sees in the Units tree; an agent-led unit names its lead agent and its agent-led sub-units, and a bare name that two share answers with the paths to choose from; `GET /api/directory/unit`, `agnes directory unit --responsibilities` and `directory_unit` search all of a unit's Responsibilities, not only the first 100.
