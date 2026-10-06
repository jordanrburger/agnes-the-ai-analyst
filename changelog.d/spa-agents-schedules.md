### Internal
- Built a React `/agents/schedules` page (`web/src/routes/agents/schedules.tsx`,
  `web/src/features/agent-schedules/`) on the `IndexPage` archetype, alongside
  the Jinja page it has not replaced yet (`web/spa-routes.json` keeps the
  route `spa: false`, so `app/web/templates/agents_schedules.html` keeps
  serving production, now also reachable at `/_legacy/agents/schedules` for
  parity testing). Both renders share `app/web/static/css/agent_schedules.css`.
