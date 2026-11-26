### Added
- **The chat agent now uses a package's stored quality report.** `describe` (and `agnes schema`) returns `quality` for a table in a data package you can see that has a report, with the table's mark, the package score, grade, summary and measured time; the agent guidance says to answer quality questions from the report first, profile only when there is none, and never profile a restricted table.

### Fixed
- **A restricted table no longer offers a request that cannot be made.** When access requests are not set up, the chat card only links the package page, the agent tells the person to ask the people who manage the data, and it no longer suggests requesting access.
- **A new quality report with `components[].share` outside 0 to 100 is refused with 422.** `share` is documented as a percentage from 0 to 100; reports stored before keep showing.
