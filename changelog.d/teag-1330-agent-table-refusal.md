### Fixed
- **An agent that queries a table outside its reach is now told which access is missing and to stop retrying.**
  The `query` and `schema` refusal for an agent run names the agent and the gap: the table is not attached
  to the agent (its owner can attach it under "What it can reach" in the agent builder), its owner cannot
  read it, or the person running a shared agent cannot. It tells the agent to report this instead of
  retrying. A shared conversation gets the same treatment for a table one of its participants lacks.
  Before, both got the analyst wording ("ask an admin… run `agnes pull`"), which an agent cannot act on, so
  scheduled agents kept hitting the same table on every run.
