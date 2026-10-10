### Fixed
- On the DuckDB app-state backend, chat reads no longer return another statement's result when two threads use the chat store at once. A session lookup that raced a concurrent write could come back empty or wrong, which, among other things, made a turn stop refuse to escalate. This also removes the intermittent failures of `tests/test_chat_turn_stop.py` in the merge queue.
