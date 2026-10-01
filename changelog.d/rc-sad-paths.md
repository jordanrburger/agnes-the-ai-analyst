### Internal
- Add sad-path tests to `tests/remote`: generators that build broken files at test time (truncated and corrupt documents, wrong extensions, encoding traps, exact-size files, broken zip and gzip archives) and remote tests for the P1 hypotheses of the content sad-path plan, each asserting a clear error with nothing stuck or left behind.
