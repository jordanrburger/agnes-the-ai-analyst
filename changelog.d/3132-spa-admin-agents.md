### Internal
- `/admin/agents` has a React build behind `spa: false` in `web/spa-routes.json`,
  composed from the shared index patterns and reading `GET /api/admin/agents`.
  The Jinja page still serves `/admin/agents` and also answers at
  `/_legacy/admin/agents`; its styles moved to `css/admin_agents.css` so both
  renderings share them (#3132).
