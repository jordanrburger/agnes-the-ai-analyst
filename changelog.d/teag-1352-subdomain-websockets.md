### Fixed
- **Hosted apps that use WebSockets, such as Streamlit, work on an app subdomain again.** Every WebSocket
  handshake to `<slug>.<subdomain_base>` failed with a 500 before it reached the app, so a Streamlit app
  never rendered past its loading screen; the path form `/apps/<slug>/` was not affected. The subdomain
  routing now reads the session cookie in a way that works for WebSockets too, and still records the
  `data_app.access` audit entry for a logged-in visitor.
