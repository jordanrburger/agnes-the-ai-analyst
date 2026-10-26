### Internal
- **A pull request that changes only backend Python no longer runs the frontend
  gates.** Services, repositories, connectors, models and other Python that
  names no template or static file and declares no route now select nothing; a
  router, wherever it lives, selects the gated pages that call its routes, and
  a route or OpenAPI operation that no gated page calls selects nothing. The
  merge queue, `main` pushes and manual runs still run every gate, and
  `frontend-gates` stays the required check that stops a page broken by a
  backend change before it lands.
