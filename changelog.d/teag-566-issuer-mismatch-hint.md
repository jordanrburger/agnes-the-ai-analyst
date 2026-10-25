### Fixed
- **`agnes auth login` no longer tells you to sign in to the server named in a
  mismatched sign-in callback.** When the browser callback names a server other
  than the one you started the sign-in for, the sign-in is still refused. The
  message no longer names that other server; it says the callback named a
  different server and, if your server is the one you meant, to ask your
  administrator to check its public URL and sign in with `--server` set to that
  address.
