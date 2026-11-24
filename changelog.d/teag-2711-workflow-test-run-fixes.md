### Fixed
- **A workflow step's checks can test the step's own output.** `checks: [{validate: "$ask.output.count > 0"}]`
  was refused at save as an unknown reference, although the run evaluates it against the step's answer.
- **A typo in a reference to a step's output is refused at save.** `$sum.output.markdwn`, where the step
  declares the field `markdown`, now gives `unknown_output_field` with the fields the step has.
- **A denied workflow approval says why.** The step and the run read "approval denied for step mail: …"
  with the reason, for example that the approver agent no longer exists.
- **`agnes workflow activate` says when it did not activate.** Without a needed `--acknowledge`, the
  output starts with "Not activated:" and what to do, before the readiness report.

### Changed
- **An agent approval names the agent that decides.** A bare `approval: agent` or `agent or person`
  was always denied when the run reached it; it is now refused at save (`invalid_approval`). Write
  `agent($bindings.<name>)`.
