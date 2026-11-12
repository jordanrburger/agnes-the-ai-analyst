### Fixed
- **List search fields stay readable on tablet widths.** The toolbar above a
  list now wraps when its row is full instead of squeezing the search field, and
  below 1024 px the result count sits on its own line so it no longer jumps while
  you type. On People at 768 px the search field was 81 px wide; it now keeps its
  full width.
- **An open Inbox item or agent always has the page's main heading.** With an
  item open on its own (tablet or phone width) its title is the page's `h1`;
  beside the list it is an `h2` under the list's title, and its sections step
  down with it. Before, an open Inbox item had no heading at all and an open
  agent's name was a second `h1` on wide screens. Nothing changes visually.

### Internal
- **Headings get their level from where they sit and their look from their
  class.** New `RecordTitle` and `SectionTitle` patterns pick `h1`, `h2` or `h3`
  from the page layout (`usePaneSectionTag()` joins `usePaneTitleTag()`), and
  `PageHeader`, `ActorHeader`, the Inbox pane and `DetailPage` use them. The
  paper and next-look theme sheets style bare `h1`–`h3` with zero specificity,
  so a component class always wins; the titles the themes used to restyle by
  tag are now named in the theme sheets instead. `scripts/verify_syncmap.py`
  warns when a PR adds a raw `h1` or `h2` to a route or feature. The rule is
  under "Headings" in `web/src/patterns/README.md`.
