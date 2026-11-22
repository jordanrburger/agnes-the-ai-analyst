### Fixed
- **Chat no longer crashes when a busy server is slow to confirm the model.**
  Each new chat sandbox switched to its model on the first message, and the
  agent's check of that model with the API timed out when the server was under
  load, which crashed the sandbox. The sandbox now starts on the right model,
  so the first message makes no check. A later model change that cannot be
  confirmed is retried once; if it still fails, that message ends with an error
  asking to send it again, and the chat keeps working.
- **A chat turn whose sandbox crashed now ends instead of hanging.** When the
  sandbox running a turn crashed and was restarted, the web chat, MCP and
  headless callers waited for an end that never came, and the sandbox stayed
  running and kept its slot until the session's time limit. With durable chat
  turns on (the default on the managed fleet), the turn now ends as interrupted
  and the sandbox can pause as usual. A restart that fails or is given up after
  three crashes now ends the turn too. The server log records the
  crashed runner's last error, with its text and error output included only
  where the instance's content export policy allows chat content.
