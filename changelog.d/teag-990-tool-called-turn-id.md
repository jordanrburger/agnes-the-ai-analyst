### Added
- **Usage reporting ties a chat tool call to its answer.** A `tool.called` product event made while chat is answering now carries the `turn_id` of that answer, for both the Kai engine and the sandbox runner. Calls from outside chat carry none.
