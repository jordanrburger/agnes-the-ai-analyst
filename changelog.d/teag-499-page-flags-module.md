### Internal
- The agent-builder and chat page-data flags (instruction history, artifact
  reach, standing instructions, report actions, voice, Pin to Home, web
  journey metrics, default agent) moved from `app/web/router.py` to
  `app/web/page_flags.py`; the page-data APIs and the SPA shell import them
  from there.
