### Changed
- **People has two tabs, Org chart and List, and the views light up the chart.**
  Everyone, My unit, Leads, Agents and, for admins, Needs fixing sit above both
  tabs: on the List they filter, on the chart they open the paths to every match
  (folding the colleagues on the way into "+ N more here"), fade what does not
  match, say how many matches sit under each card and fit the view. A Unit filter replaces the Units tab,
  agents show by default, and a click on a person or an agent opens a panel beside
  the chart or the list instead of a new page (details, team, Responsibilities,
  then Open profile, or Ask and Open agent for an agent you may use); Find a
  person opens that panel too, and the views sit inside the Org chart card. Export… opens
  one dialog (PNG or SVG, whole chart, screen or branch, photos, highlighted
  cards only, transparent background); Compact, the colour toggle, the
  breadcrumb and the focus view are gone. `agnes directory reporting-lines` and
  the `directory_reporting_lines` MCP tool take the same `highlight`, `unit` and
  `reveal` options. See People in the user docs.

### Fixed
- **People list and chart.** Not in the directory reads up to 10,000 accounts and says when
  it stopped; the chart's Reset to default restores both the levels and the agents; opening a
  chart panel is a step Back returns to; an agent's panel lists every agent under it; a unit
  filter keeps the same people on both tabs; reveal offsets follow the order the chart draws;
  an exported branch keeps its connectors and the title of an agent-led unit.
