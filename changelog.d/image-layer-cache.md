### Internal
- **The image build reuses its heavy layers between commits.** The Dockerfile
  installs the locked dependencies, the embedding model and the ADBC Snowflake
  driver before it copies the source and sets the build's version, and the
  release workflow imports the previous image as build cache, so a push builds
  and uploads only the layers its commit changed instead of the whole image.
  The cache is dropped once a day, so the system packages still pick up
  security updates daily. The image's contents are unchanged.
  `scripts/ci/install-from-lock.sh` takes
  `--no-project` to install the dependencies without the project itself.
