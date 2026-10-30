### Internal
- `read_agnes_ca_pem`, which decides whether the setup prompt inlines the
  server's TLS chain, moved from `app/web/router.py` to
  `app/web/tls_trust.py`; the setup instructions and the welcome template
  import it from there.
