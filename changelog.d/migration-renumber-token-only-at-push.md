### Internal
- The migration-renumber workflow pushes with a short-lived GitHub App token instead of a personal access token, set up
  through the `migration-renumber` environment's `MIGRATION_RENUMBER_APP_CLIENT_ID` and
  `MIGRATION_RENUMBER_APP_PRIVATE_KEY`. Only the final `git push` receives the token, from a new bare repository the pull
  request never touched; preparing and committing the renumber run on the Actions token, and the job that runs a pull
  request's code no longer saves a uv cache.
