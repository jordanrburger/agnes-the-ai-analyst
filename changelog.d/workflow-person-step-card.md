### Changed
- **Workflows**: a person step reads as a short card. A task line written `Label: $step.output.field` shows as a labelled row, a long value is shortened behind **Read more**, and the task keeps its line breaks instead of running into one paragraph. A decision is one click: **Approve** and **Reject** for a yes-or-no answer, one button per option for a choice of two to five options, with the note behind **Add a note**. When it was asked and when it expires sit on one line under the answer. The workflow designer keeps person-step tasks short, puts the summary first and gives a pick between a few options buttons.

### Fixed
- **Workflows**: a person step without an answer shape whose name says approve or OK (`approve_reply`, `triage_ok`) shows **Approve** and **Reject**, as the workflow guide already said; before, it asked for typed text.
- **Workflows**: a person step that waits for an answer is marked **Needs you** on the run page and the diagram, like an action that waits for an approval; before, it read **Running**.
