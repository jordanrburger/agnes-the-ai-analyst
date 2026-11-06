### Added
- The ops export accepts a Keboola personal access token (`kbc_pat_...`) as its
  Storage token. It is sent as `Authorization: Bearer` with the new
  `ops_export.project_id` setting as `X-KBC-ProjectId`, to both the connection
  and the import host. `project_id` (digits only) is a destination setting fixed
  once provisioned, taken by the provisioning call, `POST
  /api/admin/ops-export/setup` and `agnes admin ops-export setup --project-id`,
  and shown by `status`.

### Changed
- Provisioning the ops export, or storing a `kbc_pat_` token, without a project
  id is refused with `422 project_id_required`. Other tokens keep working
  unchanged with `X-StorageApi-Token`.
