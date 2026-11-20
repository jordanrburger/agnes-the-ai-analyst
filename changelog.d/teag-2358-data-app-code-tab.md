### Added
- **Read and change an app's code from its page.** The Code and Changes tabs on an app's page and in the chat's app pane list files and folders, open and edit files, upload files and folders, rename and delete, and show what a draft changes against live. Everyone who can view the app can read; editors save into their draft (the first save creates it) and can revert a file. Selected lines go to Agnes with Ask Agnes, and the app pane shows what Agnes changed in her last turn with Review changes and Undo. See [Reading and changing an app's code](/documentation/data-apps).
- **Update a draft from live and publish.** A draft that is behind live offers Update draft from live, with conflicts settled per file (Ask Agnes, Keep mine, Take live, or git); Publish deploys the draft and removes it. The Your draft menu switches between drafts and live, and Compare with compares against another draft or an earlier live version. CLI: `agnes app code ls|show|diff|put|update` and `agnes app draft publish`.
- **Copy from live.** A draft can copy the names of variables and secrets the live app has, without showing any value; `agnes app secrets copy-from-live`.
- **Run in draft.** A job can be run once in a draft after a confirmation, with `AGNES_RUN_MODE=draft`; a draft job never runs as a service account. A draft that ships `keboola-config/supervisord-dev/` reloads on save.
- **Code tab limits.** `data_apps.code_open_max_bytes`, `code_tree_max_entries`, `code_upload_max_file_bytes`, `code_upload_max_bytes` and `code_upload_max_files` in `instance.yaml`, read on every call.

### Fixed
- **A git push to an app's live branch (`agnes-live`) is refused.** Changes reach live only through a draft and Publish; push to `main` or to a draft's branch.
