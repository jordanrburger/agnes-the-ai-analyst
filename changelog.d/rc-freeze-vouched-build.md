### Internal

- The nightly RC freeze now takes only a build whose `release.yml` run finished with a passed `smoke-test` job. While the run of the build behind `:rapid` is still going, the freeze waits (`RC_BUILD_WAIT_S`, polling every `RC_BUILD_POLL_S`) and reads `:rapid` again, instead of handing fleet a build its candidate cut then refuses as unvouched.
