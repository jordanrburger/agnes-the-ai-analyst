### Changed

- Web: every date and time on React pages now reads the same way: relative ("5 minutes ago") when under 7 days old, otherwise the date and time in your browser's locale and time zone, with the exact local and UTC time on hover.

### Internal

- Web: new `Timestamp` pattern and `timeFormat` helpers, the `dates` UX principle (proposed) and its guard `web/src/patterns/ux-dates.test.ts`; every route and feature now formats dates through the pattern.
