### Internal
- **The workflow readiness check no longer loads the document-ingest runner.** It now reads the list of table file types from a small module of its own, which also stops a test order in CI from leaving a stand-in repository inside the runner.
