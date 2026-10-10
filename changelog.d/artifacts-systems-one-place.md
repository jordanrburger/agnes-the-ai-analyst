### Changed
- **Design systems and content systems live only in the Artifacts page's tabs.** `/artifacts/design-systems` and `/artifacts/content-systems` now redirect to `/artifacts?view=design-systems` and `/artifacts?view=content-systems`. The tabs gained what the standalone pages had: **New design system** leads with a prompt to give your agent, the Content systems tab has **Add content system** with its prompt and steps, and admins get **Add worked examples** there. Selecting a content system now opens its details beside the list instead of leaving the page: when to use it and when not to, its outline or limits, **Copy chat prompt**, and **Use in new artifact**, which opens New artifact with it picked. Cards lead with when to use each one, and an ⓘ beside the title explains how document types, writing styles and design systems fit together. The full guide pages at `/artifacts/content-systems/{slug}` stay, without their own tab strip and Add button, and lead back to their card. The Content systems tab now lists every content system instead of the first 50, and the command palette finds it.

### Removed
- **The standalone design systems page and the content systems gallery.** Their links in the New artifact dialog, the user guide and the chat agent's web guide point at the tabs instead.

### Internal
- **`FitGuide` items accept links.** Its `fits` and `misfits` take React nodes instead of plain strings, so a "Not a fit" line can link to the alternative. Existing string callers are unchanged.
