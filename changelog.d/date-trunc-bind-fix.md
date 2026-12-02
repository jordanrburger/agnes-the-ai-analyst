### Fixed
- **Report sections using `date_trunc` on a date filter now show their numbers.** An artifact
  live-data query or certified query that truncated a date parameter, such as
  `date_trunc('month', $report_date)`, always failed with "The bound statement does not match the
  template", so the section stayed empty and every open of a per-reader report re-ran all of its
  queries. These queries now bind and return their results.
