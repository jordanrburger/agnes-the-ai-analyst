### Fixed

- SR-L14: A failed Google, Microsoft, Keboola or generic SSO sign-in callback no longer writes the raw OAuth error text, which the caller of the callback URL controls, into the server log; the log line carries only the error type. Other failures in those callbacks keep their traceback.
