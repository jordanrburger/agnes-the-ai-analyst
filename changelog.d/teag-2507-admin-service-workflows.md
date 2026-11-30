### Changed
- **Service workflows moved to the admin area.** They and the built-in jobs
  are on **Admin › Service workflows**, a new item in the admin menu, with
  **New service workflow** there: say what it should do, and it opens an
  empty service workflow in the diagram where the designer adds the app job.
  The **Workflows** page lists only people's workflows, with no tabs, and its
  **New workflow** always creates a personal workflow. A service workflow's
  own page opens in the admin area too, at
  `/admin/service-workflows/<id>`, and leads back to the admin page; an old
  link to its `/workflows/<id>` page or to `/workflows?view=service` opens
  the new place.
