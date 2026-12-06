### Internal
- The `docker-build` job of `ci.yml` pulls its Docker Hub images at the same time instead of one
  after another, still logged in and still before any code of the pull request runs. A pull that
  fails four times fails the step, as before.
