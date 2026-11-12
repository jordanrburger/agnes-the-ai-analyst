### Fixed
- **List search fields stay readable on tablet widths.** The toolbar above a
  list now wraps when its row is full instead of squeezing the search field, and
  below 1024 px the result count sits on its own line so it no longer jumps while
  you type. On People at 768 px the search field was 81 px wide; it now keeps its
  full width.
- **An open Inbox item or agent always has the page's main heading.** With an
  item open on its own (tablet or phone width) its title is the page's `h1`;
  beside the list it is an `h2` under the list's title. Before, an open Inbox
  item had no heading at all and an open agent's name was a second `h1` on wide
  screens. Nothing changes visually.
