### Fixed

- **Workflows:** a workflow that publishes an artifact no longer fails at run time when its version note, filled in from an earlier step, is longer than 200 characters. The note is shortened to at most 200 characters, ending in …, and the approval shows the shortened note. The workflow designer now writes a short fixed note.
