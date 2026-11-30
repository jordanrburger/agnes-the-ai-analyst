### Added
- **The Workflows list shows what each workflow does and lets you act on it.**
  - A card shows the workflow's first steps in order and its schedule in words ("Mondays at 7:00").
  - Quick look (on the card, in the row or with the space bar) opens a details panel beside the list: state, schedule, next and last run, owner, versions, every top-level step and the recent runs.
  - Run now, Fill in the form…, Pause and Resume are in each workflow's ⋯ menu and in the panel, shown only to the people the workflow's page shows them to.
  - `GET /api/workflows`, `agnes workflow list --json` and `workflow_list` return each workflow's step outline (`steps`, `step_count`), its `schedule` and `timezone`, `viewer_is_deputy` and `needs_reactivation`, read in one query for the whole list.
