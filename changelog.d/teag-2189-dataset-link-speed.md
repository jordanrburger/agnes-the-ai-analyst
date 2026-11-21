### Fixed

- Linking or unlinking a dataset of a large semantic model no longer leaves the dialog on "Saving…" for tens of seconds. The save re-projects the model without re-reading the table registry for every dataset and without rewriting metrics and column descriptions that did not change; on a model of 155 datasets and 1008 metrics, linking dropped from about 11 s to under 1 s and unlinking from about 6 s to about 0.3 s on a local database.
- A re-projection no longer rewrites metrics and column descriptions that did not change, so their "updated" time now moves only when the content does.
