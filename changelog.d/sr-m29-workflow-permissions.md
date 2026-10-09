### Internal

- SR-M29: every GitHub Actions workflow now declares its own top-level `permissions:` (read-only by default), and `release.yml` grants repository and package write only to the job that tags and publishes the image, so a branch push no longer holds issue or repository write rights in its smoke, end-to-end and workflow-level scope.
