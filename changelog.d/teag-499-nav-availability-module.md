### Internal
- The rail and page-guard predicates (notifications, artifacts, issue
  reports, company decisions, workflows, onboarding, agent conversations,
  topics, channels, personal agent, user memory) moved from
  `app/web/router.py` to `app/web/nav_availability.py`, so the SPA shell,
  documentation gates and feature availability no longer import them from
  the Jinja router. The router's duplicate of
  `app.library_page.data_apps_nav_enabled` is gone.
