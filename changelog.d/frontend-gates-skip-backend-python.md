### Internal
- **A pull request that changes only backend Python no longer runs the frontend
  gates.** Services, repositories, connectors, models and other Python that
  renders no page, names no template or static file and declares no route now
  select nothing, and a route or OpenAPI operation no page calls selects
  nothing too; the merge queue, `main` pushes and manual runs still run every
  gate, and `frontend-gates` stays the required check that stops a page broken
  by a backend change before it lands.
