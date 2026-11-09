### Fixed
- **The Conversation Taxonomy now counts one time window.** Conversations and
  Share in the table, group headers, node panel and child tables follow the
  chosen window, like Success already did, so a row no longer reads "21
  conversations, 100% success" when the window holds 1. A Theme's count now
  matches the Themes table. All-time counts appear only where they are labelled
  "all time". `agnes admin session-analysis taxonomy list` and `show` print the
  same window figures, with the all-time count in brackets.
- **Session analysis no longer shows a percentage on a tiny count.** A rate shows
  its count ("62% · 8 of 13"). Below 10 conversations it shows only the count
  ("3 of 8") with no coloured pill, and the 4-week trend counts only weeks with
  at least 10, otherwise it reads "Too few".
- **The Topics fact shows the real number of Topics**, not the number the
  grouping asked for. The daily trend tiles lead with the window's figure and name
  the latest day in the footnote.
- **A Topic with no Category now says how it relates to Unplaced.** The "Not in a
  Category yet" group shows its conversations in the window and that they count
  under Unplaced, and the Themes section says what Unplaced means.
