### Fixed

- The MCP source builder can now check a connection that needs a bearer token before the source is saved: the token typed into the form is sent with the check and used for that one connection only (never stored or logged), and editing a source falls back to its stored secret.
