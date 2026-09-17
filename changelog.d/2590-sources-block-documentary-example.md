### Fixed
- **The `sources` block's only worked example was shaped like a computed
  figure, so a documents-only answer had nothing to imitate.** Two
  acceptance-run answers built entirely from files — one naming five across
  the prose, one quoting a contract's fee and term out of one — rendered
  **Sources — none declared** on a build that already carries the #2507
  parser fix (that fix held: both answers' `assumption:` lines parsed and
  rendered without issue). The gap was upstream of the parser: the model
  wrote no `document:` line at all. The instruction asking for one already
  existed, but everything around it — the one worked example, the
  `table:`/`metric:` bullets, the date-range/proxy-column assumption
  vocabulary — described provenance for a figure, so a prose answer reached
  through search or the fact graph did not read as the case the block
  covers. `app/initial_workspace_default/CLAUDE.md` and
  `config/claude_md_template.txt` now carry a second worked example: no
  `table:`, no `metric:`, no `assumption:`, three `document:` lines, and a
  plain statement that a file named or quoted in the prose belongs in the
  block regardless of which tool found it. A prompt change is not provable
  by a unit test — this fixes the instruction, and the new example is
  pinned well-formed, parseable, and identical across both files by the
  section's existing drift guard; whether it changes what a live model
  actually writes is being verified separately.
- **A persona-backed agent was excluded from that rule by its own wording.**
  A persona replaces the workspace prompt and appends a condensed copy of
  this contract, whose trigger sentence scoped the block to "an answer that
  reports a figure" — which by its own terms leaves out the documentary
  answer the fix above is about, so the change to the two prompt files
  reached no agent that had a persona. The rail now triggers on an answer
  resting on anything read or queried, and carries its own two-line
  documents-only example. A guard pins all three carriers, so a fourth
  cannot be added without teaching the same case.
