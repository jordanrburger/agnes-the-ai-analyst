### Internal
- The macOS desktop workflow no longer runs on backend `cli/*` changes: the desktop CLI contract test checks those on Linux in the required `test` check (and runs on pull requests that touch them), and a regenerated contract sample or chat JSONL golden still starts the Swift run.
