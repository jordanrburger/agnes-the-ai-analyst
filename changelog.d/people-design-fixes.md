### Changed
- **People matches the approved design after the R&D test.** The People list
  has the Everyone, My unit, Leads and Agents views with counts, Answers for and
  Agents columns and a preview when you rest on a face. Reporting lines is a
  tree of cards with People and People and agents views, Expand all, Collapse
  all, a legend and a link to report a correction, started from a lead with
  Show their reporting line on that lead's card; an agent-led unit sits under the agent that leads it. Units has
  Find a unit and a Not in the directory entry. A person's card always offers
  Ask ‹agent›, Report a correction and Also owns, and its facts say which source
  each came from. Admin → Directory lists its sources before the first import
  and shows Agents in the directory and Switches.

### Fixed
- **An agent can put itself under another agent by name.** `parent_agent_id`
  takes an agent's exact name as well as its id.
- **Find Who Can Help in an agent chat** sees the Capabilities of every agent
  the person may run, not only the chatting agent's own.
- **Searching People for an agent-led unit's name** finds the person who
  answers for it and its agents.
- **Placing an agent no longer invites rewriting its instructions:** the
  settings tool says to pass only the place fields.
