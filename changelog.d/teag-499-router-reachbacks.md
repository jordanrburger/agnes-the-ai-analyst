### Internal
- The last helpers the new web modules reached back into `app/web/router.py`
  for moved out: the local-dev `?preview=` switch (`app/web/dev_preview.py`),
  the admin-nav user and rights readers (`app/web/chrome_state.py`) and the
  bound artifact chat URL (`app/web/artifact_page_state.py`). The router now
  imports from them, not the other way round.
