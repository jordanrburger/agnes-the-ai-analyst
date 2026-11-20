### Fixed

- Session analysis now judges a task run that delivered its result by that result. The run's own conversation usually holds only the message that started it, so the model saw a task with no answer, recorded it as cut off mid-task and counted it as a failure. A run that failed after delivering still counts as a failure. Rows already stored keep their verdict until re-extracted; the conversation panel marks them as extracted from a different transcript.
