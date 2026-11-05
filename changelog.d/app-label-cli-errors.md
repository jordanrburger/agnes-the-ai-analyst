### Fixed
- **`agnes app label` says what went wrong.** An invalid label (empty, longer than 40 characters, more than 20 on an app) now prints the reason instead of only `invalid_label`, and `agnes app label|labels` on an instance with My labels switched off says so instead of printing `data_app_labels_disabled`.
