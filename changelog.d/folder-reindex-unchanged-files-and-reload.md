### Fixed

- Folder Reindex counts a file as unchanged when any earlier sync of the connection already indexed that version, so it no longer downloads and re-indexes every file of the folder after a parallel sync, and its notification no longer reports unchanged files as changed.
- Reloading a collection page while a folder reindex runs keeps showing its progress, and the page reloads once it finishes, instead of showing the old date and an enabled "Reindex folder" button.
