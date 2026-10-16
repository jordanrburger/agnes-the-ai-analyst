### Added

- Hosted and linked apps can have collaborators: people or groups the owner lets change the app too (deploy, settings, secrets, files, tables, logs). Set them in the Share dialog (**Can edit**), with `agnes app collaborators ls|add|rm`, `PUT /api/data-apps/{slug}/collaborators` or the `data_app_collaborators` MCP tools. Collaborators cannot delete the app, change who it is shared with or manage collaborators; on an app that reads data as its owner, adding one needs an explicit confirmation. App responses now carry `my_role` and `can_edit`.

### Changed

- A collaborator also reads and writes the app's own tables, like the owner. Apps you collaborate on count as **My work** and show in your Library.
