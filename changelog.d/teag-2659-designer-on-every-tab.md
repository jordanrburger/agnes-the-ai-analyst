### Changed
- **The workflow designer is on every tab of a workflow's page and knows what
  you have open.** It keeps its conversation when you switch between Diagram,
  Readiness, Runs, Waiting for you, Definition and Settings, on personal and
  service workflows. Its header names what you are looking at, such as
  **About: run wfr_… (failed)**, and a question that names nothing is about
  that. A change it proposes from another tab opens the Diagram tab and lands
  there; it still never saves by itself.
- **Ask the designer what happened in a run.** It reads a run's steps, what
  each action sent and every approval, with its decision and reason (for
  example an approving agent that could not answer), and explains what stopped
  it and what to do. The run's detail now lists each approval's decision code
  and reason. The designer only reads runs.
