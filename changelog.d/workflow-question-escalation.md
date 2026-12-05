### Added
- **A workflow question nobody answers can go on to a second person.** In a
  person step's panel, fill in **Escalate after (hours)**, then pick **Escalate
  to** and **Who can answer then**; in YAML the step takes
  `escalate: {after_hours, to, mode}`. After that many hours without an answer
  the question also goes to the manager of whoever was asked (`to: manager`,
  from the People directory) or to a person or role you bound. With
  `mode: add` both can answer and the first answer counts; with
  `mode: hand_over` only the second person can. The second person gets it in
  their Inbox under "Needs you", and its page says who was asked first and
  since when. A question is escalated once and keeps its expiry. If there is
  nobody to escalate to, activation is not blocked: the readiness check shows
  a warning that names the step, and in a run the owner is told once while the
  question stays with the first person. A test run never escalates. See
  /documentation/workflows.

### Changed
- **The workflow readiness check can show a warning.** A check with the status
  `warning` is listed with the checks to look at but does not block activation
  (`agnes workflow readiness` prints it as `WARNING`, the API and MCP return
  `status: "warning"`). A client that treats every status other than `ok` as
  blocking should read `blocking_count` or `ready` instead.
- **Switching a person step to "No answer, only a message" says what it
  removed.** The step's panel names the answer fields, checks or escalation
  that went with the answer, and Undo brings them back.

### Fixed
- **The "Ask the designer" bar no longer covers a step's panel.** While a
  step's panel is open in the workflow diagram, the bar and the designer
  docked at the bottom end at the panel's left edge.
- **The Answer field of a person step is no longer empty.** A step that waits
  for an answer shows *The person answers* in its panel; before, the field was
  blank until someone picked a value.
