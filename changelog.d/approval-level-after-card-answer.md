### Fixed
- **"Everything except critical" now keeps working after you answer an approval card.** Answering a card in web chat
  started a new turn that no longer counted as yours, so every later tool call in that answer asked again, one card
  after another. The resumed turn now counts as your turn, so your approval level applies to the rest of the answer.
- **Files read through a connected MCP service reach the agent.** A tool that returns a file as an embedded text
  resource, such as GitHub's `get_file_contents`, gave the agent only its status line, so the agent retried the call
  and asked for approval again. The file's text now follows the tool's answer. A tool with masked fields leaves the
  file out and says so, because fields inside a file cannot be masked.
