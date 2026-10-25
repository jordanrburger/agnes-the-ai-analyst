### Fixed
- **`agnes auth login` no longer tells you to sign in to the server named in a
  mismatched sign-in callback.** When the browser callback names a server other
  than the one you started the sign-in for, the sign-in is still refused. The
  message no longer names that other server; it says the callback came from a
  different server and, if your server is the one you meant, to ask your
  administrator for its configured public address and sign in with `--server`
  set to it, or to set `server.public_url` to the address you used.
