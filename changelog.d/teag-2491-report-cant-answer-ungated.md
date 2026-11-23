### Fixed

- An agent in a run without a person (agent API, schedules) can now file `report_cant_answer` when it is stuck. The tool no longer asks for approval, which nobody could give in such a run. `report_issue` still asks.
