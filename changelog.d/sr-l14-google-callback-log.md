### Fixed

- SR-L14: A failed Google, Microsoft, Keboola or generic SSO sign-in callback no longer writes text controlled by the caller of the callback URL or by the token endpoint into the server log; a failed token exchange logs only the exception type. Failures after a successful exchange keep their traceback.
