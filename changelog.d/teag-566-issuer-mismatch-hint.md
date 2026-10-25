### Fixed
- **`agnes auth login` no longer tells you to sign in to the server named in a
  mismatched sign-in callback.** When the browser callback names a server other
  than the one you started the sign-in for, the sign-in is still refused. The
  message no longer names that other server: it warns not to sign in again with
  another address unless you expected this, and, if your server is the one you
  meant, to ask your administrator to check its public URL and sign in with
  `--server` set to the address they give you.
