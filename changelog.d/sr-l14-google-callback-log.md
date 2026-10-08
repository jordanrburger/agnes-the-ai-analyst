### Fixed

- SR-L14: A failed Google sign-in callback no longer writes the raw error text, which the caller of the callback URL controls, into the server log; the log line carries only the error type.
