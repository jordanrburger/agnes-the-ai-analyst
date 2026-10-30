### Internal
- The web double-submit CSRF helpers (`web_csrf` cookie, mint, set, refresh,
  check) moved from `app/web/router.py` to `app/web/csrf.py`; the SPA shell
  and the password provider import them from there.
