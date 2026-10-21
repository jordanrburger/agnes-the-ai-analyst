### Internal

- The frontend gates run selectively on pull requests: only the pages a diff can reach through the web import graph, the OpenAPI snapshot or an API router, and the full suite whenever the mapping is unsure. The merge queue, `main` pushes and manual runs still run every gate, and one stable `frontend-gates` check now answers for the workflow, ready to be made required.
