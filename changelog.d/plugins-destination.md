### Changed
- **A Plugins page for skills, plugins and connections, behind the `plugins_destination`
  switch (#5323, off by default).** Switched on, the sidebar gets a Plugins row and
  `/plugins` lists Skills, Plugins and Connections; the Library keeps data, files, memory
  and definitions, with no Overview. Old Library tabs, `/marketplace`, chat and agent
  "Connect" links, sign-in returns and builder hand-offs open the matching Plugins tab.
  Plugins rows say what each item does and offer one button (Add, Added, Always on;
  Sign in, Reconnect, Connected), verified items come first, and a plugin's details list
  the skills inside it. A skill or plugin you build is added to your own stack as soon as
  you can use it. Publishing linked apps points at the Apps page. Off, the Library keeps
  its Overview and every band, and `/plugins` opens the Library. Ignored while `named_browse_destinations` is on.
- **Library and Plugins are one list each**, grouped by kind with a slice to narrow to one
  kind; old `?view=` links still open their kind, and Ask or search works on both.
- Connections say "Be one of the first to try it" when the user count is hidden.
- In the new look, search tags navigation results **Go to** and heads them **Places**, and
  the Definitions glossary tab reads **All terms**.
- Generated names keep business acronyms upper case (ARR, NPS, ROI, KPI, CRM, Q1-Q4 and
  more). Titles people typed are left as written.

### Added
- **A "What Agnes knows" map at the top of the Library, behind the `library_knowledge_map`
  switch (#5315, off by default; needs the graph on).** It shows the entities and
  relationships found in the documents you can read, coloured by type, with a panel per
  entity listing its connections and the documents behind it, and opens full screen in
  3D. Entities with no relationships still appear, and an entity's Show in Library
  button only shows when Library items are tagged with it.

### Internal
- `StatusLabel` and `theme/status-ink.ts` are removed; the Library draws states with
  `StatusMark` like every other page.

### Fixed
- With `plugins_destination` on, a skill or plugin an admin made required for your group no
  longer offers a switch that fails; the row says Always on.
