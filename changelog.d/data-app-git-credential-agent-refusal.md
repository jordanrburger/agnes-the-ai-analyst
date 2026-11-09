### Fixed
- **An admin's connector or Kai engine token can no longer obtain the push
  credential for someone else's data app.** Before, a Kai engine token got a
  24-hour credential that carried the app owner's identity and outlived the token
  that asked for it. `POST /api/data-apps/{slug}/git-credential` and the
  `data_app_git_credential` MCP tool now answer `403
  sandbox_credential_not_allowed` to those tokens when the admin does not own the
  app, even if they are also a collaborator, and creating a draft returns a URL
  with no credential. The app's owner and a collaborator who is not an admin keep
  both on their own tokens; a browser session and `agnes app git-credential` are
  unchanged.
