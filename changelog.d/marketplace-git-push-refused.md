### Fixed
- **Security: the marketplace git repository can no longer be pushed to.** `/marketplace.git`
  served its bare repository through `git http-backend` with push enabled, so any user with a
  personal access token could push a commit into the repository that every user with the same
  plugin grants clones as their marketplace, including hooks and scripts that run on their
  machines. Push requests (`git-receive-pack`) now get `403` before the repository is touched,
  and the backend runs with `http.receivepack=false`. A refused push is still recorded as
  `marketplace.git_push`, now with result `denied`, and a push advertisement request
  (`info/refs?service=git-receive-pack`) is recorded as a push rather than a fetch.
