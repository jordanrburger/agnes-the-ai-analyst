### Changed
- **Read aloud reads what a reader sees.** The text is taken from the page
  opened once in the render service's isolated browser, with its scripts
  running, so a paragraph hidden by a style, a closed section, or the other
  language of a page with a language switch is no longer read. Without the
  apps runner, read aloud reads the page's HTML as before.
