### Changed

- **Session analysis: the Instance settings panel shows only the settings an admin chooses.** The cadence, the wait after the last message, parallel extractions, the cold-refit interval, the Conversation Taxonomy, failure-issue and Topic Findings thresholds and the Correct Refusal model no longer appear under Session analysis in `/admin/server-config`. They keep their defaults, and a value already set, or set in `instance.yaml` or with `agnes admin config apply`, still applies.
