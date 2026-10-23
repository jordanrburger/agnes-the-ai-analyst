### Internal
- The formal-models workflow's spec listing and TLC model checks run on the
  self-hosted CI runners when `AGNES_CI_SELF_HOSTED` is `true`: TLC on the
  2-CPU scale set, with the JVM capped at two processors and a 3 GiB heap so
  it stays within the pod's request on a shared node. The Lean build stays on
  GitHub-hosted runners, whose image has the `zstd` its toolchain archive needs.
