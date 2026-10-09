### Internal
- **A fuller C4 model of Agnes, with tooling for agents and reviewers.** The
  model in `docs/c4/` grew from 75 to 195 elements with 896 relationships,
  correcting what an audit found the code contradicted.
  `scripts/c4.py` (replacing `scripts/validate_c4.py`) checks the model, shows
  one element (`show`), prints the architecture delta of a branch (`diff`) and
  generates `docs/c4/MODEL.md` and Mermaid `docs/c4/DIAGRAMS.md`. The review
  rules (`REVIEW.md` §5, `agnes-reviewer-rules` §12) keep the model in step
  with the code.
