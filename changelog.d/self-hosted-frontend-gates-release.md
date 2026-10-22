### Internal
- The Frontend gates workflow and the Linux jobs of the Release workflow run on
  the self-hosted CI runners when `AGNES_CI_SELF_HOSTED` is `true`, like
  `ci.yml`: the gate shards on the 1.5-CPU scale set, the image build, smoke test
  and bind-mount test on the Docker scale set, which pull their Docker Hub
  images while logged in. The macOS app build and the rollback workflow stay on
  GitHub-hosted runners.
