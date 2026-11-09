### Removed
- **Client-side navigation is no longer a switch: every instance uses it.**
  The `spa_client_navigation` rollout switch (`instance.client_navigation`)
  and its Look & feel toggle are gone. The React app draws the rail and the
  admin navigation everywhere, and moving between pages no longer reloads the
  document. One server route now serves every page; whether a page is turned
  on, who may open it and whether its record exists is decided by the API the
  page calls, and the page shows the off, refused or not-found state itself,
  on a direct link as well as after a click. That changes the status code
  of a direct link: a page that is turned off, a record the caller may not
  open and a record that does not exist used to answer 404, 403 or a
  redirect, and now answer 200 with the page's own off, refused or
  not-found state, so an uptime or link checker that reads the status code
  sees 200 for those links. A signed-out visitor is still redirected to
  sign in, and a non-admin opening an admin page still gets 403. A leftover
  `instance.client_navigation` key in `instance.yaml` is ignored.
