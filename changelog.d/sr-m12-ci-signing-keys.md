### Internal

- SR-M12: The CI smoke-test stacks (`docker-compose.ci.yml`, used by the release smoke test, the bind-mount e2e job and the PR docker smoke job) no longer carry fixed JWT and session signing keys; each job generates random ones per run.
