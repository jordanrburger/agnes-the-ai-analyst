### Fixed
- **A service workflow whose app is stopped is no longer ready to activate.** Readiness reports
  `app_not_runnable` while the app it starts a job of is not deployed and running, instead of staying green
  and pausing the workflow on its first run. A test run only simulates the job, so it no longer fails on a
  stopped app.
- **Saving a service workflow warns when no deployed app declares the job it names** (`job_not_found`).
- **Handing a workflow over gives the documented reasons.** A service workflow, or any workflow handed to
  Agnes, answers `409 instance_workflow_owner_fixed`; handing one to a service account answers
  `409 workflow_owner_not_person`.
- **A bulk reassign that did not move a workflow no longer warns that it was paused.** The workflow warning
  is shown only for artifacts that moved.
