### Internal
- The backend overlay (`state/instance.yaml`) and the migration lock now follow `DATA_DIR` when they are read instead of being fixed when `src.db_state_machine` is first imported, and the parsed-overlay cache is keyed by that path. A running instance behaves the same; a process whose `DATA_DIR` changes, as in the test suite, no longer reads another directory's backend.
