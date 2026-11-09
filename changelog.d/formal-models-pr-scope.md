### Internal
- **formal-models checks only the models a PR changes.** TLC reads nothing
  outside `formal/`, so a PR that changes only code a model maps repeated
  `main`'s result; it now runs no model check and names the models to re-read
  in a notice and the job summary. A change to `run_tlc.sh` or the workflow
  still checks every model, the Lean proofs build only when a Lean project
  changes, and the weekly run checks everything.
