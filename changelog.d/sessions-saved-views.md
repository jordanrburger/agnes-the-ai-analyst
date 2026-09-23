### Added

- `/admin/sessions` can now **save a filter set by name** and re-apply it in one click — the window, anchor, user, model, surface, outcome, review state, tag, rating, errors-only, search term and sort, minus the page offset (a view that opens on page 3 of a list nobody has seen page 1 of is a bug report waiting to happen). Applying a view lands on exactly what was saved: a filter the view does not carry goes back to its default rather than inheriting whatever was on screen, and the paired dropdowns repaint with it. Saving a name that already exists replaces that view, and editing any filter by hand drops the picker back to None rather than leaving it naming a view the results no longer match. Postgres-only (`session_saved_views`, migration `0144`); a DuckDB-backed instance hides the control rather than offering one it cannot fill.
- `/admin/sessions` gained a **Rating** filter beside Review and Tag, so the good/bad call a reviewer records is also something you can filter the list by.

### Fixed

- `/admin/sessions` filter controls now state the value actually in force when it is one their option list does not contain — a window outside the five presets, or a user or model with no sessions in the window (which a saved view or a shared link can both name). Both used to fall back to showing "Any"/the previous label beside rows that were still filtered.

- A saved view carrying a `rating` filter now actually applies it. The filter was stored and restored into the page's state, but no request ever carried it, so a view named for the bad sessions listed every session instead.
