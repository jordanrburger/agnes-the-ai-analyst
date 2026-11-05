### Fixed
- **A hosted data app served at `/apps/<slug>/` on the main Agnes host (in-chat
  preview or `data_apps.allow_same_origin`) can no longer replace the sign-in
  `session` cookie, set cookies for the rest of Agnes, or widen a service
  worker's scope over the whole site.** The proxy now drops an app's
  `Set-Cookie` for `session` or for a `Path` outside `/apps/<slug>/`, and its
  `Service-Worker-Allowed` header. An app on its own subdomain keeps its own
  `session` cookie.
