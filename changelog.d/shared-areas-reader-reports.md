### Fixed
- **A link in a shared note now opens.** `agnes knowledge-repo shared read` and the
  `shared_knowledge_read` tool take a link as the note shows it (`design`, `design.md`,
  `sub/notes.md`) and open the one note shared with you that it names, answering with its
  full path; a name that fits several lists their full paths. Before, only the exact full
  path opened. A note you cannot see still answers
  the same way whether or not it exists. See
  [Notes shared with you](/documentation/shared-with-me).
- **The "not shared with you" answer names a command that exists where you asked.** The
  command line points to `agnes knowledge-repo shared`, an agent to `shared_with_me`.
- **`agnes knowledge-repo shared --json search …` prints JSON, and `--owner` given before
  `search` limits it to that person.** Both were ignored before, and the ignored `--owner`
  searched everyone. An `--owner` before `read` that differs from the owner `read` names is
  refused with the corrected command.
