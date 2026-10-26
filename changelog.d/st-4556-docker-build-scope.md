### Internal

- CI: the `docker-build` job on a pull request now runs only when the diff touches what the image build reads (the Dockerfile and the files it copies, `web/`, `pyproject.toml`, `uv.lock`, the compose files, the smoke-test inputs and `ci.yml`), and it reuses layer cache from the `stable` image on GHCR. The merge queue still builds and boots the image on every merge.
