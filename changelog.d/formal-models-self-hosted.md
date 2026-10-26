### Internal
- The formal-models workflow's spec listing and TLC model checks run on the
  self-hosted CI runners when `AGNES_CI_SELF_HOSTED` is `true`: TLC on the
  2-CPU scale set, with the JVM capped at two processors and a 3 GiB heap so
  it stays within the pod's request on a shared node. The weekly scheduled
  run, whose slow configurations can run for hours, stays on GitHub-hosted
  runners, and so does the Lean build, whose toolchain archive needs the
  `zstd` that only the GitHub-hosted image has.
