### Changed
- Error pages (404, 403, 500 and the rest) and the "isn't turned on here"
  page of a switched-off feature are drawn by the React app inside the usual
  shell, on every path, with the same status codes and the same copy: the
  not-shared request for an admin, the admin-package bridge, view-as and
  paused admin mode, the reference on server faults and the developer detail
  under `DEBUG=1`.

### Removed
- The server-rendered `error.html` and `feature_off.html` templates and their
  stylesheet rules.
