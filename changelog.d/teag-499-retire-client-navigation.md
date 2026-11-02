### Removed
- **Client-side navigation is no longer a switch: every instance uses it.**
  The `spa_client_navigation` rollout switch (`instance.client_navigation`)
  and its Look & feel toggle are gone. The React app draws the rail and the
  admin navigation everywhere, and moving between pages no longer reloads the
  document. One server route now serves every page; whether a page is turned
  on, who may open it and whether its record exists is decided by the API the
  page calls, and the page shows the off, refused or not-found state itself,
  on a direct link as well as after a click. A leftover
  `instance.client_navigation` key in `instance.yaml` is ignored.
