### Fixed

- With Can't-Answer Reports turned on, an agent in a run without a person (agent API, schedules) on the Claude Code and Copilot harnesses can now file `report_cant_answer` when it is stuck. The tool no longer asks for approval there, which nobody could give in such a run. `report_issue` still asks, and the kai engine is unchanged.
