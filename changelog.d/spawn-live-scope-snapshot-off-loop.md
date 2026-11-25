### Internal
- Starting a chat session no longer blocks the gateway event loop while its agent scope snapshot is written, so other sockets and requests stay responsive under load.
