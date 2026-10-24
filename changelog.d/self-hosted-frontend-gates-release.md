### Internal
- The Frontend gates workflow and the Linux jobs of the Release workflow run on
  the self-hosted CI runners when `AGNES_CI_SELF_HOSTED` is `true`, like
  `ci.yml`: the gate shards on the 2-CPU scale set, the smoke test and bind-mount
  test on the Docker scale set; the smoke test pulls its Docker Hub images while
  logged in. The image build, the macOS app build and the rollback workflow stay on
  GitHub-hosted runners.
