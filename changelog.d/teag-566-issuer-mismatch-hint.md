### Fixed
- **`agnes auth login` no longer tells you to sign in to the server named in a
  mismatched sign-in callback.** When the browser callback names a server other
  than the one you started the sign-in for, the sign-in is still refused. The
  message no longer names that other server: it tells you to sign in again only
  with an address your administrator gives you, and to ask them to check that
  the server's public URL is set and correct.
