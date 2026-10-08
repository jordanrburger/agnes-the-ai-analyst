### Internal
- **The C4 model in `docs/c4/` is now a map of the source.** Every file under
  `src/`, `app/`, `cli/`, `connectors/`, `services/` and `web/` belongs to
  exactly one container or component through a `code` property, and the model
  grew from about 45 to 194 elements with 890 relationships, correcting what an
  audit found the code contradicted. `scripts/c4.py` (replacing
  `scripts/validate_c4.py`) checks ownership, answers `where` a file belongs,
  prints the architecture delta of a branch (`diff`) and generates
  `docs/c4/CODEMAP.md` and Mermaid `docs/c4/DIAGRAMS.md`. CI runs the check on
  every pull request, and the review rules (`REVIEW.md` §5,
  `agnes-reviewer-rules` §12) cover what CI cannot see.
