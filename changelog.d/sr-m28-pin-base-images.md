### Internal

- SR-M28: Docker base images (`python`, `node`, `uv`) are pinned by multi-arch digest in every Dockerfile that pulls them, a Dependabot `docker` block keeps the digests current, and a guard test fails on an unpinned `FROM` or `COPY --from`.
