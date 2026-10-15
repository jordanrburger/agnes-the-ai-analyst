### Changed

- `/admin/data-packages/new` and `/admin/data-packages/{package_id}/edit` are now the React package builder on the shared builder shell, and `/admin/store/submissions` and `/admin/store/submissions/{submission_id}` are now React pages with view tabs, search, a filter menu and a sortable queue. The previous pages stay at `/_legacy<path>` for comparison.

### Fixed

- The pulsing "In review" badge in the store submissions queue no longer fades its text below readable contrast.
