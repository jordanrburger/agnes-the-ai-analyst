### Fixed
- Web chat: when the assistant's sandbox cannot start (for example the host is out of memory), the chat connection now closes with a dedicated code instead of failing inside the server, and the page stops retrying after a few attempts and says the assistant could not start and to try again in a moment. Before, it reconnected every few seconds for as long as the page stayed open.
