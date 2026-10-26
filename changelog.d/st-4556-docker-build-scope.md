### Internal

- CI: the `docker-build` job on a pull request now runs only when the diff touches something in the Docker build context (anything `.dockerignore` does not exclude, plus the compose and smoke-test files the job uses and `ci.yml`), and it reuses layer cache from the `stable` image on GHCR. The merge queue still builds and boots the image on every merge.
