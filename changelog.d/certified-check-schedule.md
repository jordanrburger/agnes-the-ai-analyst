### Added
- Admins can set the time of the daily certified-query check sweep as `certified_queries.check_time` (HH:MM, UTC, default 02:30) in Server config; a change applies without a restart. A certified query's page now shows its last check and the next scheduled sweep, or that it is not checked automatically when no artifact uses it.
