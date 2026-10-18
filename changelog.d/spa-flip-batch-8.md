### Changed

- `/admin/data-packages/new` and `/admin/data-packages/{package_id}/edit` are now the React package builder on the shared builder shell, and `/admin/store/submissions` and `/admin/store/submissions/{submission_id}` are now React pages. The previous pages stay at `/_legacy<path>` for comparison.
- The store submissions queue has one search box (name, version or submitter) and a filter menu where several statuses and types can be chosen at once. `GET /api/admin/store/submissions` takes `q` and comma-separated `status` and `type` values.
- The store submission pages no longer open inside the Inbox pane; the Inbox shows them natively.

### Fixed

- The pulsing "In review" badge in the store submissions queue no longer fades its text below readable contrast.
- The chosen option of a single-choice toggle group is now clearly marked, and choosing a group in the package builder's access step no longer shifts the row.
