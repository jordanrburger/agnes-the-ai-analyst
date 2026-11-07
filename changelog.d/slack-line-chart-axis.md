### Fixed
- **Slack trend charts show the change, with readable dates.** A line chart
  image in a rich Slack reply now scales its value axis to the data and labels
  it, instead of starting at zero and flattening the trend; area charts keep a
  zero baseline. Date labels are spaced by their width so they no longer run
  into each other, the curve no longer overshoots between points, and the
  last-value label sits above the line where there is room.
