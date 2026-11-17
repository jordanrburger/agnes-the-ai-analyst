### Fixed
- **Agents read a refused tool call as a sentence with its hint.** When Agnes refuses an MCP tool call with a message (for example an Editor locking an artifact's look, which only the owner may do), the agent now gets the message, the hint and the error code in plain words instead of a raw JSON object.
