### Changed
- **An agent step's budget in the diagram editor reads as money and says what
  it is part of.** **Budget for this step** shows the amount in dollars with
  the workflow's budget per run beside it, and an empty field shows what
  applies without it (5 USD, or less when the run budget or the admin's ceiling
  is lower). When one answer of the step's agent can cost more than the step may
  spend, a warning under the field names the model and that cost. Before, the
  amounts were help text that showed only while the field had focus. A step
  stopped at its budget shows its spend meter, its time and the agent's last
  answer on its own card in the run, and the fix reads **Raise the step
  budget** when the step's own budget stopped it.
