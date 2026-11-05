### Fixed
- **A hosted data app served at `/apps/<slug>/` on the main Agnes host (in-chat
  preview or `data_apps.allow_same_origin`) can no longer use its HTTP response
  headers to replace the sign-in `session` cookie, set cookies for the rest of
  Agnes, widen a service worker's scope over the whole site, or change
  site-wide browser policies.** The proxy now drops an app's `Set-Cookie` for
  `session`, for a `Path` outside `/apps/<slug>/` or with a `Domain`, and its
  `Service-Worker-Allowed`, `Strict-Transport-Security`, `NEL`, `Report-To`,
  `Reporting-Endpoints` and `Set-Login` headers. An app on its own subdomain
  keeps its own `session` cookie.
