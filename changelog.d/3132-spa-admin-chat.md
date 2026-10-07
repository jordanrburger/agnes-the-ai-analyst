### Internal

- A React build of the admin **Chat runners** page (`/admin/chat`) now sits beside its Jinja page, which is also served at `/_legacy/admin/chat`; the route is not flipped yet. Once it is flipped, a browser request to `/admin/chat` gets the SPA shell while API callers still get JSON. The React page follows a session's `run.log` in a side panel rather than the browser console, and reports a failed tail or kill instead of failing silently.
