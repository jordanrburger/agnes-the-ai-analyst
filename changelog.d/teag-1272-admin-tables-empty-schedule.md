### Fixed
- **Editing a Keboola table on Admin → Tables with refresh "On a schedule" and no schedule saved it as "every sync cycle".** Save now refuses it with "Enter a schedule (e.g. every 6h, daily 03:00) or choose another refresh mode." on the Schedule field, as the classic page did. A table that already has an empty schedule still opens on "On a schedule" with the field empty.
