# Container images

Every container image Agnes runs, builds on or tests with is pulled from a
private registry Keboola controls. The rule itself is in
[`CONTRIBUTING.md` → *Container images come from our private registries*](../CONTRIBUTING.md#container-images-come-from-our-private-registries);
this page lists the registries, the mechanisms that keep them filled, the
procedure for the rare manual copy, and the references that still break the
rule.

## The registries

| Registry | Holds | Filled by |
|---|---|---|
| `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream` | Every Agnes app build: channel tags (`stable`, `rapid`, `daily`, `standard`), `stable-YYYY.MM.N`, `vX.Y.Z`, branch builds | `release.yml`, `promote-daily.yml` and `rollback.yml` on every build, through Workload Identity Federation ([`RELEASING.md` → *Artifact Registry mirror*](RELEASING.md#artifact-registry-mirror)) |
| `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases` | Everything a fleet release or platform runs (`agnes`, `kai-agent`, `kai-sandbox`, `caddy`, `postgres`) under immutable `<release id>` / `<platform id>` tags | The keboola/agnes-fleet release and platform cut: the merge that adds a manifest copies each image from the source it names, by digest |
| Keboola's own private Artifact Registry repositories (for example `keboola-prod-artifacts`) | Images other Keboola teams build (`kai-agent`, `kai-sandbox`) | Those teams' pipelines; the fleet cut reads them as sources and copies into `agnes-releases` |

Both are readable by `keboola.com` and every service account in the Keboola
organization; `agnes-releases` also by every project under the fleet folder and
the external readers the fleet's `infra/fleet-control` names. An identity
outside these, such as a customer's own project, needs a grant managed in
keboola/agnes-fleet. A developer machine reads them after
`gcloud auth configure-docker europe-west1-docker.pkg.dev`; a VM reads them with
its service account through the same credential helper, which the
customer-instance startup script configures for every `*-docker.pkg.dev` host
it is given.

## Keeping a version available automatically

A version bump in code must not depend on someone remembering a copy. Before a
reference merges, one of these makes the version it names available in the
registry it is pulled from, in this order of preference:

1. **A fleet release or platform manifest (preferred).** keboola/agnes-fleet
   names every image an instance runs in `releases/<release id>.yaml` and
   `platforms/<platform id>.yaml`, each by its source and digest. The pull
   request that adds the manifest checks that every image is readable at its
   source, and its merge copies each one into `agnes-releases` before any
   instance is applied. A new image is added to that machinery
   (`releases/README.md`, `platforms/README.md` in keboola/agnes-fleet), and a
   bump is a new manifest naming the new digest.
2. **The Agnes app image.** Every build lands in `agnes-upstream`; nothing to
   add.
3. **Any other image** (a CI-only image, a build stage outside the fleet's
   manifests): a workflow that copies the version the code names into a
   private repository when the reference changes, and a check that fails the
   pull request when the referenced tag or digest is missing there. Adding
   that workflow is part of the pull request that introduces the image.

The pull request description names which mechanism covers each image it adds
or bumps.

## Manual copy: the approved exception

When no automatic mechanism is possible yet, a manual copy is allowed only
after the person you work for approves it explicitly. The pull request
description records the approval, and the copy follows this procedure:

1. Resolve the source by digest, never by a moving tag:
   `crane digest <source>:<tag>`.
2. Copy by digest into the private repository under an explicit tag:
   `crane copy <source>@<digest> <registry>/<name>:<tag>` (or
   `gcloud artifacts docker images copy`).
3. Verify the copy resolves to the same digest:
   `crane digest <registry>/<name>:<tag>`.
4. Reference the copy by tag and digest in code.
5. Add a row to the register below. Every later bump of that reference repeats
   steps 1-4 before its pull request merges and updates the row; the pull
   request states the copied digest.

### Register of manual copies

| Image | Source | Private copy | Approved by, date | Replaced by automation when |
|---|---|---|---|---|
| — | | | | |

## References that still break the rule

Existing code is not precedent: these are migrations, not patterns to copy.

| Reference | Where | Pulls from |
|---|---|---|
| `image_repo` default `ghcr.io/keboola/agnes-the-ai-analyst` | `infra/modules/customer-instance/variables.tf` | GHCR |
| `${AGNES_IMAGE_REPO:-ghcr.io/keboola/agnes-the-ai-analyst}` fallbacks | `docker-compose.prod.yml`, `docker-compose.postgres.yml`, `scripts/ops/agnes-auto-upgrade.sh`, `scripts/ops/agnes-state-applier.sh` | GHCR |
| `caddy:2-alpine`, `postgres:16-alpine` fallbacks | `docker-compose.yml`, `docker-compose.postgres.yml`, the customer-instance startup script | Docker Hub |
| `redis:7-alpine`, with no override variable | the customer-instance startup script (extraction lane) | Docker Hub |
| `data_apps_runtime_image` default and `APPS_RUNNER_IMAGE_PREFIX` | `infra/modules/customer-instance/variables.tf`, `docker-compose.yml` | `keboolapublic.azurecr.io` (public) |
| Build stages `python:3.13-slim`, `node:22-alpine`, `ghcr.io/astral-sh/uv` | `Dockerfile`, the docker chat sandbox `Dockerfile` | Docker Hub, GHCR |
| `redis`, `caddy`, `prom/prometheus`, `gcr.io/cadvisor/cadvisor` | `docker-compose.mtier.yml` | Docker Hub, gcr.io |

On-prem installs point the image overrides (`AGNES_IMAGE_REPO`,
`AGNES_CADDY_IMAGE`, `AGNES_POSTGRES_IMAGE`) at whatever registry the customer
uses ([`on-prem-deployment.md`](on-prem-deployment.md)); this page governs the
defaults Agnes ships and the images Keboola runs.
