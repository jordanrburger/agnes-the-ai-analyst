### Added
- **Composed artifacts: publish an HTML artifact as parts and change its words, numbers and look separately.**
  Instead of one page, an author or agent sends the design (CSS, optionally on a pinned design system), the
  page script, the content as simple tagged text and named static datasets; Agnes checks the content against an
  allow-list (no scripts, styles or inline styles), gives every block an id, builds the page readers get and
  writes the Markdown agents read itself, with a data table under every chart. Charts read a dataset with
  `<agnes-chart data="...">` and page scripts with `Agnes.dataset(name)`; every reader can read the datasets.
  Small operations change one part: a block's text, a block, one value in a dataset, a piece of CSS or script,
  and `take` brings back an older version's design or script, refused when it relies on blocks or datasets the
  content no longer has. The receipt lists every part's fingerprint before and after and whether the design,
  the script and the structure stayed the same. The owner can lock the design and script so every publish
  that would change them is refused. `agnes artifact create|update --parts`, `agnes artifact part`,
  `agnes artifact lock`, MCP `artifact_part_read` and `artifact_lock`, `parts` on `artifact_create` and
  `artifact_update`. Off by default behind the `artifact_content_and_design_separation` switch. See
  [Artifacts](/documentation/artifacts).
