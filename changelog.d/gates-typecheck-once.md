### Internal
- The frontend gates regenerate the API types and run the TypeScript
  typecheck only on a manual dispatch, in one shard. On a pull request, in
  the merge queue and on `main` the `web-static` job of the required `test`
  check runs both whenever a web input changed, so the typecheck ran three
  times per commit and now runs once. The web jobs now also run when a file
  outside `web/` that a web source imports changes (for example
  `src/stored_file_name.json`), which no check typechecked before unless the
  gates happened to run.
- A failed frontend-gates step in the merge queue now ejects the entry at
  once: the shard skips the client-navigation smoke, uploads its report and
  cancels the run instead of waiting for the other shard.
