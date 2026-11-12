### Internal
- The gzip middleware sends a response's start exactly once and before its body whatever order Starlette's
  responder emits them in, so it also works on Starlette 1.10, where an event stream's start went out twice and
  an uncompressed body went out before its start. The E2E image now installs its dependencies from `uv.lock`
  with `scripts/ci/install-from-lock.sh`, like the production image and CI.
