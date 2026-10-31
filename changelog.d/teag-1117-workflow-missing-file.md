### Fixed
- **`agnes workflow` commands that read a local file now say `Path not found: <file>`** instead
  of `internal CLI error (FileNotFoundError)` when the file is missing: `validate`, `create`,
  `update`, `import-bpmn` and `--input @FILE` on `test-run` and `form submit`. A directory or
  unreadable file gets `Error: cannot read <file>: <reason>`, and an `import-bpmn --draft-out`
  path that cannot be written gets `Error: cannot write <file>: <reason>`. Each exits 1.
- **`agnes agent trigger create --prompt-file` and `agnes admin ops-export token|setup --token-file`
  check that the file exists** and refuse a missing file or a directory with a usage error (exit 2)
  instead of `internal CLI error (FileNotFoundError)`, like the other file options.
