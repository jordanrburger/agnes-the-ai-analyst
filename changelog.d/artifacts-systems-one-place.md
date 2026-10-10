### Changed
- **Design systems and content systems live only in the Artifacts page's tabs.** `/artifacts/design-systems` and `/artifacts/content-systems` now redirect to `/artifacts?view=design-systems` and `/artifacts?view=content-systems`. The tabs gained what the standalone pages had: **New design system** leads with a prompt to give your agent, the Content systems tab has **Add content system** with its prompt and steps, and admins get **Import worked examples** there. The content system guide pages at `/artifacts/content-systems/{slug}` stay, and their tabs now open the Artifacts page. The Content systems tab now lists every content system instead of the first 50, and the command palette finds it.

### Removed
- **The standalone design systems page and the content systems gallery.** Their links in the New artifact dialog, the user guide and the chat agent's web guide point at the tabs instead.
