### Fixed
- **A linked-apps sync no longer stops on a slug that another app already holds.** The new app is skipped, the run goes on, and the sync result reports how many were skipped in `slug_conflicts`. Creating, linking or drafting an app now checks the slug up front and answers `slug_exists` at once.

### Internal
- Groundwork for moving apps to trash, off until its rollout switch `data_app_trash` is turned on: a migration adds `trashed_at` and `trashed_by` to the app registry, the app repositories hide trashed rows unless asked, and one slug check serves create, link, draft and sync.
