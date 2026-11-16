### Added
- **Admins can run an instance workflow: a workflow owned by the Agnes
  identity that may only start one granted service app job.** Create one with
  `agnes workflow create --instance` (or `instance: true` on
  `POST /api/workflows`), grant its job with `agnes workflow grant-job`, and
  activate, pause and resume it as any admin. The job runs with its service
  account's rights; the workflow keeps running when the admin who activated it
  leaves, and revoking the grant or deactivating the account stops new runs.
  Behind the `agent_workflows_engine` switch. See
  [the admin guide](/documentation/admin-instance-workflows).

### Changed
- **A workflow can be handed only to an active person.** Handing a workflow to
  a service account or a system identity is refused, through the workflow
  handover, the admin ownership transfer and the bulk reassign alike.
