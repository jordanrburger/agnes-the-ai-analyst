### Fixed
- **Links the chat agent gives you now open.** The web chat agent sometimes
  linked to its own sandbox relay (`http://127.0.0.1:<port>/agnes-api/...`)
  for pages such as settings or the CLI install page, which nobody outside
  the sandbox can open. The agent now gets the instance's public address and
  builds every link meant for a person on it, on both chat engines; with no
  public address configured it gives the path instead.
- **Session analysis no longer flags local sign-in callbacks.** A link such
  as `http://localhost:1717/OauthRedirect`, where a command-line tool on your
  own machine receives its sign-in, is no longer counted as a
  `foreign_link_host` failure. Links to the sandbox relay still are.
