### Internal
- The reader smoke matrix (`tests/test_reader_smoke_matrix.py`) starts one server and one workspace per module instead of per command, and asserts that no command writes to the workspace; its wall time drops from about 84 s to 22 s at two workers.
