### Fixed

- In the staged React `/chat` (still off by default), a chat opened from an agent's page now runs as that agent: it shows the agent's name and greeting, and the answer comes from the agent instead of the default assistant.

### Changed

- The staged React `/chat` (still off by default) takes the new-look layout of today's chat: the answer's sources, "How I got this" and assumptions sit in one quiet row, suggested follow-ups are buttons under the answer, the header is compact, the composer is one line and sits under the headline on a new chat with the starter questions as chips, and the approval card leads with "needs your OK". Answers read in a 720px column without a per-answer avatar, their actions show on hover (always on the latest answer), and follow-ups are quiet rows under the latest answer. An answer shows its steps as one line above the text that runs live while it streams, a failed answer reads as one line with Retry, a pending approval docks above the composer, and files are cards that open their preview.
