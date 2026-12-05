### Added
- **See how your sessions and chats were rated.** My activity has a Ratings view with each category's score and Yes or No, searchable by thread id; a super admin's Ratings list on the Session analysis page searches the same way.
- **Report a wrong rating** from the Ratings view, `agnes sessions report` or the `session_rating_report` tool. The report is an issue that administrators with transcript access read.
- Read the earlier ratings of your own sessions with `agnes sessions ratings --history` or the `session_ratings` tool with `history`: those made while the session was yours, nobody else's. A super admin reads everyone's with `--history --all` (`--csv` for a spreadsheet); that read is audited and has no MCP tool. Earlier ratings page with `--cursor`, newest rating first.
- **Sessions record whether they hold a key or token.** A new `secrets` category comes from the built-in secret scan; the rating service never sees the keys. AWS access keys and private key blocks are masked like every other key the scan finds; stored ratings and their checked parts are unchanged, only the text sent to the rating service and shown to others is masked more. A provider's own `secrets` answer is ignored; one stored before this version never loosens that session's decision. Action `record` by default; see [How your sessions are classified](/documentation/session-classification).

### Fixed
- An action made looser while a session was running now loosens that session once it ends; before, the stricter decision stayed until new content or an admin override.
- Session analysis no longer sends keys and tokens from a conversation to its model; they are masked first, the same way as for the rating service.
- Private keys written with indented, quoted or space-separated lines, and PGP key blocks with a `Version:` or `Comment:` line, are now masked whole before a conversation goes to the rating service or session analysis; before, only their first line was masked.
