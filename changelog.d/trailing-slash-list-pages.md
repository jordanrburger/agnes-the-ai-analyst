### Fixed
- **A list address typed with a trailing slash opens the list.** Addresses like
  `/metric-catalog/`, `/knowledge/definitions/`, `/certified-queries/`,
  `/decisions/` and `/semantic-layer/<model>/` used to reload the page endlessly
  on a blank loading screen: the server read them as a record with an empty id
  while the app read them as the list. They now redirect to the same address
  without the slash. An empty id where no list sits beside it, such as
  `/artifacts/content-systems/`, shows the page-not-found screen.
