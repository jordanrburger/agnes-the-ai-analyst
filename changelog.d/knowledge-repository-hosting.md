### Added
- **Personal Knowledge Repositories: Agnes can host a private git copy of a
  person's Scout vault that only that person fetches and pushes.** Behind the
  new `knowledge_repository` switch (off by default, Postgres only) and offered
  to members of `knowledge_repository.include_groups` (empty, so nobody, until
  set). A person creates it with `agnes knowledge-repo create` (or
  `POST /api/me/knowledge-repository`) and pushes to
  `/knowledge-repository.git` with their own token; the address names no user
  and always resolves the caller's own repository, so agent, sandbox, connector
  and service-account tokens, view-as and admins get `404`. A push is refused,
  with nothing written, when it is not a fast-forward of `main`
  (`repository_ref_refused`), touches a Local-Only Path
  (`local_only_path_pushed`: Scout's machine plumbing such as `.scout-cache/`,
  `.scout-state/`, `.claude/` and `.env*`, which cannot be removed, plus paths
  the person adds with `agnes knowledge-repo local-only add`; personal notes and
  the inbox sync),
  carries a secret file (`secret_file_pushed`) or passes
  `knowledge_repository.max_blob_mb` / `max_repository_mb`
  (`repository_too_large`). Admins see counts and sizes
  (`agnes admin knowledge-repo list`) and can erase one
  (`agnes admin user knowledge-repo erase`), never read it; deleting a user
  erases their repository. `agnes groups list --json` lists the groups a person
  can share with (the share targets), with their ids. See the "Your Personal
  Knowledge Repository" page.
