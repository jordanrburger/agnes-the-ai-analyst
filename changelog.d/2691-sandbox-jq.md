### Fixed
- **A chat turn no longer dies on `jq: command not found`.** The workspace
  `CLAUDE.md` tells the agent to read a single catalog row with
  `agnes catalog --json | jq '.tables[] | select(.id=="<id>")'`, but the
  `chat.provider: docker` sandbox image never shipped `jq` — and the agent
  could not recover: no root in the container, and under
  `chat.docker_egress_mode: none` no route to the apt mirrors either. It
  degraded to a worse discovery path with one `command not found` line in the
  transcript as the only trace. The image now installs `jq`, and
  `agnes.chat-sandbox.contract` bumps `4` → `5`. **Operators on the docker
  provider need an image rebuild** — automatic on a VM deployment, where
  `scripts/ops/agnes-chat-sandbox-image.sh` rebuilds whenever the build
  context's hash moves; a manual `docker build` for a hand-built tag. The
  `kai-agent` provider builds its sandbox image outside this repo, so this
  change does not reach it.
