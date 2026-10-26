### Fixed
- **The People page no longer scrolls sideways on a phone.** When someone had
  not pulled data for over a week, the hidden label of the Last pull warning
  mark escaped the table's own scroll area and widened the whole page by a few
  hundred pixels at 375 px. A wide table now keeps every hidden label inside
  the area it scrolls in, on every page that uses the shared table wrapper.
