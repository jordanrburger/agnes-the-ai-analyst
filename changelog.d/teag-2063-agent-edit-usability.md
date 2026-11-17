### Changed
- **Agents can edit an artifact's text without guessing the operation format.** The artifact edit tool and
  `POST /api/artifacts/{id}/edits` now publish every operation (`replace_text`, `set_text`, `insert_block`,
  `delete_block`, `set_block`, `set_data`, `put_data`, `patch_part`) with its exact fields and an example, and
  an operation with a wrong field is refused with the fields it takes and one valid example. Behind
  `artifact_content_and_design_separation`.
- **The artifact outline says where each text sits.** Every span lists its enclosing elements, the nearest
  heading, its place in reading order and, when the same words appear more than once, which occurrence it
  is and the text around it, so "the link below the box" can be picked without downloading the page.
  `agnes artifact outline` lists the version readers see when `--version` is left out, and a page cursor
  works only with the version it was issued for.
- **Edit receipts end with a sentence to quote and name the render step.** The receipt adds `summary`
  (for example `v7 from v6: 2 text changes, markup unchanged; the look was not checked.`) and its notice
  points to `artifact_render` / `agnes render ID --version N`; `agnes artifact --help` points to
  `agnes render` too. The artifact-publisher skill (1.12.17) is now offered for "change a sentence or a
  number in an existing artifact" and carries a short edit recipe.

### Fixed
- **Text changed by an artifact edit stays readable in the Markdown companion.** `Plán & cíle` is written as
  it is instead of `Plán &amp; cíle`; characters Markdown would read as markup get a backslash. The hint of
  `agnes artifact part` on a version that is not composed names the CLI command as well as the tool.
