### Changed

- **Admins can see who opens each app over a chosen period.** The Apps page (`/admin/apps`) has a period switch (7, 30, 90 days or all time) and shows opens, different people and last opened per app for that period; you can sort by most opens, most people or recently opened. `GET /api/admin/data-apps/usage` takes an optional `days`, and the counts follow the `open_counts` switch as before.
