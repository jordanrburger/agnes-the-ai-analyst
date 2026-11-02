### Fixed

- **Screen readers hear detail-page sections one level below the page title.**
  Section titles on every detail page (a Library collection or file, a memory
  domain, a metric, a certified query, Settings, a person in Admin) are now
  level-2 headings under the page's level-1 title instead of skipping to
  level 3, so the heading outline no longer jumps a level (axe
  `heading-order`). Beside a list, where the record's title is level 2, the
  sections stay level 3. The look is unchanged.
