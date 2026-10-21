### Added
- **A person can search and read their own Personal Knowledge Repository from
  Agnes.** Behind the `knowledge_repository` switch (off by default, Postgres
  only). Agnes keeps an index of each repository, refreshed after every push and
  every server commit, and labels each note with Scout's per-note privacy rules
  (`visibility`, `federation_scope`, read from the pushed
  `.scout-state/privacy-policy.json`, failing closed to private). The owner
  searches it by content (`knowledge_repository_search`, `agnes knowledge-repo
  search`, `GET /api/me/knowledge-repository/search`), reads a file
  (`knowledge_repository_read`, `agnes knowledge-repo read`) and follows links
  and backlinks (`knowledge_repository_links`, `agnes knowledge-repo links`).
  Every hit is labelled "your repository"; `knowledge_search` is unchanged and
  never searches it. In chat the tools are offered, and work, only in a
  conversation that is the person's alone, with no agent or an agent they own;
  the first read makes that conversation private, keeps its prompt and
  completion content out of OTLP export, and withholds its messages from the
  admin transcript routes (`403 transcript_withheld`). What such a
  conversation hands on carries the same mark: a conversation it delegates to,
  a thread its agent posts into, and its past-chat search results, which only
  another such conversation finds. It cannot suggest an organization memory
  note, and an agent token cannot read it. Anywhere else, including a
  conversation on someone else's agent, a channel and an agent-to-agent
  origin, the answer is `403 session_not_private`. In the person's own Slack
  direct message with their own agent, every read leaves out private notes. Admins
  never read a repository or its index.
