### Fixed
- A page title made of one long unbroken word (a file name such as `scoring_rubric_with_weights_FINAL_v7`) now wraps inside the page header instead of widening the page and forcing sideways scrolling on a phone. Applies to every page that uses the shared page header, the new React pages included.

### Changed
- On a phone, the headers of admin cards (server configuration, the Template repository tab of Prompts), the Activity center, Telemetry, Sessions and user detail pages, and the chat side panels keep their title left-aligned with its actions beside or below it, instead of stacking everything in a centred column.
- The setting cards on the server configuration page and the Template repository tab of Prompts no longer leave an empty 24px band between the card's grey header strip and its contents, and the app preview pane in chat no longer has a 24px gap under its header.

### Internal
- Removed the leftover site-wide style for every `<header>` element, which silently added a divider, padding, a bottom gap and wrapping to any header that did not override them. Each header that relied on it now states its own layout, and the design-system contract test fails if a bare `header {}` rule is added again.
