### Fixed

- With Can't-Answer Reports turned on, an agent in a run without a person (agent API, schedules) can now file `report_cant_answer` when it is stuck. The tool no longer asks for approval, which nobody could give in such a run, on any chat harness. `report_issue` still asks.
