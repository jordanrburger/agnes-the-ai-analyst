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
| `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream` | Agnes app builds: channel tags (`stable`, `rapid`, `daily`, `standard`), `stable-YYYY.MM.N`, `vX.Y.Z`, branch builds (`dev`, `dev-YYYY.MM.N`, `dev-<slug>`, `dev-<prefix>-latest`), `sha-*`, and the `image-rich.yml` variants. Tags published before their workflow started mirroring them are not backfilled. Also the pgvector Postgres builds (`postgres:<version>-alpine-pgvector<version>`) a fleet platform names | `release.yml`, `image-rich.yml`, `promote-daily.yml` and `rollback.yml`, through Workload Identity Federation, while the five `AR_*` repository variables are set ([`RELEASING.md` → *Artifact Registry mirror*](RELEASING.md#artifact-registry-mirror)); the pgvector Postgres builds are pushed by hand by the keboola/agnes-fleet operator ([register of manual copies](#register-of-manual-copies)) |
| `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases/python` | The immutable multi-platform Python base used by the native chat sandbox | The fleet release owner publishes the distributed base; application `release.yml` verifies the exact index and Linux AMD64/ARM64 children read-only before publishing an app image that references it |
| `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases` | Everything a fleet release or platform runs (`agnes`, `kai-agent`, `kai-sandbox`, `data-app-python-js`, `caddy`, `postgres`) under immutable `<release id>` / `<platform id>` tags | The keboola/agnes-fleet release and platform manifests: the merge that adds a manifest copies, by digest, each image not yet published under its `<name>:<manifest id>` tag |
| Keboola's own private Artifact Registry repositories (for example `keboola-prod-artifacts`) | Images other Keboola teams build (`kai-agent`, `kai-sandbox`, the data-app runtime `data-apps/data-app-python-js`) | Those teams' pipelines; the fleet cut reads them as sources and copies into `agnes-releases` |
| `ghcr.io/keboola/agnes-rc-ui-browsers` (a private GitHub package) | The browser image the UI shard of the RC regression runs its tests in, tagged `playwright-<version>`: a by-digest copy of Microsoft's `mcr.microsoft.com/playwright/python:v<version>-noble` | `.github/workflows/rc-ui-browsers.yml` on `main`: on a push that changes `uv.lock`, or by `gh workflow run rc-ui-browsers.yml --ref main -f ref=<commit>`, it copies the source by digest unless the tag is published, checks the browsers start in the private copy, and refuses a package that is not private. A pull request that changes the Playwright version fails its check until the tag is published: dispatch the workflow for the pull request's head commit, then re-run the check. Kept on GitHub Packages because the regression can authenticate there with its own read-only token; approved by Ondřej Hlaváček, 2026-12-04 |

Both are readable by `keboola.com` and every service account in the Keboola
organization; `agnes-releases` also by every project under the fleet folder and
the external readers the fleet's `infra/fleet-control` names. An identity
outside these, such as a customer's own project, needs a grant managed in
keboola/agnes-fleet. A developer machine reads them after
`gcloud auth configure-docker europe-west1-docker.pkg.dev`. A VM reads them with
its service account through the same credential helper, which the
customer-instance startup script configures for the hosts of `image_repo`,
`caddy_image`, `postgres_image`, `redis_image`, `extraction_worker_image` and
`data_apps_runtime_image` when they are
`*-docker.pkg.dev`. It does not for `dispatcher_image`: moving it to a private
registry on another host also needs that host's credential helper configured.

## Keeping a version available automatically

A version bump in code must not depend on someone remembering a copy. Before a
reference merges, one of these makes the version it names available in the
registry it is pulled from, in this order of preference:

1. **A fleet release or platform manifest (preferred).** keboola/agnes-fleet
   names every image an instance runs in `releases/<release id>.yaml` and
   `platforms/<platform id>.yaml`, each by its source and digest. The pull
   request that adds the manifest requires each image to be already published
   in `agnes-releases` as `<name>:<manifest id>` with its digest, or readable at
   its source; its merge copies what is not yet published before any instance
   is applied. A new image is added to that machinery
   (`releases/README.md`, `platforms/README.md` in keboola/agnes-fleet), and a
   bump is a new manifest naming the new digest.
2. **The Agnes app image.** The `release.yml` builds and the channel and
   version tags land in `agnes-upstream` while the mirror is configured;
   reference one of the tags it carries (see the table above), published
   after its workflow started mirroring it.
3. **Any other image** (a CI-only image, a build stage outside the fleet's
   manifests): a workflow that copies the version the code names into a
   private repository when the reference changes, and a check that fails the
   pull request when the referenced tag or digest is missing there. Adding
   that workflow is part of the pull request that introduces the image.

The native chat sandbox uses the private Python index pinned in its Dockerfile,
distributed from `agnes-releases/python`. The current identical-digest copy and
external-reader contract are recorded in
[fleet PR 624](https://github.com/keboola/agnes-fleet/pull/624); granting external
readers access to `agnes-upstream` is not the distribution path.

With Artifact Registry authentication configured, application `release.yml`
runs `scripts/ci/mirror_sandbox_base.py --verify-only`. It derives the canonical
base registry from the Dockerfile independently of the application mirror target
and verifies the immutable index and Linux AMD64/ARM64 images. It never copies
into or obtains writer permission for `agnes-releases`. A future base bump must
be published by the fleet release owner before its application reference merges;
add the base to the manifest-owned publisher when changing its delivery rather
than making app builds a second publisher. Missing content, authentication errors
and ambiguous registry responses fail verification. There is no public fallback.

A host building the sandbox must authenticate to the base registry as well as
the application registry. For Artifact Registry, configure
`gcloud auth configure-docker europe-west1-docker.pkg.dev` for the actual build
identity and ensure it has read access. Configuring a Docker credential helper
does not grant IAM permission. On a host with another private registry, use its
normal Docker authentication and pass a SHA-256-pinned equivalent base as the
third argument to `agnes-chat-sandbox-image.sh`:

```bash
/opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh \
    "$AGNES_IMAGE_REPO:$AGNES_TAG" agnes-chat-sandbox:latest \
    'registry.example.internal/base/python:3.13-slim@sha256:<64-hex-digest>'
```

For a source build the equivalent is
`docker build --build-arg AGNES_SANDBOX_BASE_IMAGE=<private-image@sha256:digest> …`.
This is a build input, not a new runtime configuration or credential source.
The source-less helper includes it in the sandbox identity, so changing the base
requires a rebuild. An operator supplies and authenticates the chosen private
base, or builds elsewhere and distributes the completed sandbox. With no explicit
base override, a bundled release uses its verified archive and manifest.
Supplying the third argument builds the shipped context instead and no longer
uses the sealed bundle's identity.

The pull request description names which mechanism covers each image it adds
or bumps.

## Manual copy: the approved exception

When no automatic mechanism is possible yet, a manual copy is allowed only
after the person you work for approves it explicitly. The pull request
description records the approval, and the copy follows this procedure:

1. Resolve the source by digest, never by a moving tag:
   `crane digest <source>:<tag>`.
2. Copy by digest into the private repository under an explicit tag:
   `crane copy <source>@<digest> <registry>/<name>:<tag>`.
3. Verify the copy resolves to the same digest:
   `crane digest <registry>/<name>:<tag>`.
4. Reference the copy by tag and digest in code.
5. Add a row to the register below. Every later bump of that reference repeats
   steps 1-4 before its pull request merges and updates the row, or adds a new
   one while something still runs or names the earlier digest (a fleet
   platform, or another row as its base); the pull request states the digest
   of the published copy or build.

   A pgvector Postgres build replaces steps 1-3. Build for the platform the
   image runs on (`linux/amd64` for the fleet) with:
   - the base passed by its private reference and digest, one a fleet manifest
     or a row of this register names, of the target Postgres patch (a previous
     platform's base only if the patch is unchanged; a public base is mirrored
     privately by steps 1-3 and 5 first);
   - the source commit of the target pgvector release.

   Check that the built image is for that platform and reports the versions
   its destination tag names, push that image under that tag, and verify the
   tag resolves to the digest the push reported.

### Register of manual copies

| Image | Source | Private copy | Approved by, date | Replaced by automation when |
|---|---|---|---|---|
| `data-app-python-js:1.6.2_python-3.13_node-24` | `us-central1-docker.pkg.dev/keboola-prod-artifacts/data-apps/data-app-python-js@sha256:79c81b548c9d02f0e29f2cf57df42a9ab1701003340ad2e96ef397aedf67377f` | `europe-west1-docker.pkg.dev/kids-ai-data-analysis/agnes-sidecars/data-app-python-js:1.6.2_python-3.13_node-24@sha256:79c81b548c9d02f0e29f2cf57df42a9ab1701003340ad2e96ef397aedf67377f` | Renat Magadiev, 2026-11-05 | The runtime publisher mirrors new versions into this registry |
| `postgres:16.15-alpine-pgvector0.8.5` | Built from keboola/agnes-fleet `images/postgres-pgvector/Dockerfile` at `948c1219056b37ce16b9d7eca67ab674532a17ee` on `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases/postgres:plat-2026.10.26-1@sha256:0cefaabd882e42bcb2a2f3dc56d3ce4770560ba62fd7f197f1a2e008fd5731ab` with pgvector `v0.8.5` (`159b79aaad5983fb7459c1e3df2897fbb2d11788`) | `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream/postgres:16.15-alpine-pgvector0.8.5@sha256:b5148c5195fd17a2d5ef32bf60e739458cf9cd8494102c8dc903d7c3a1212d02` | Ondřej Hlaváček, 2026-11-06 | A fleet workflow builds the pgvector Postgres image, pushes its versioned tag to `agnes-upstream` and verifies the published digest |
| `postgres:16.15-alpine-pgvector0.8.7` | Built from keboola/agnes-fleet `images/postgres-pgvector/Dockerfile` at `948c1219056b37ce16b9d7eca67ab674532a17ee` on `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-releases/postgres:plat-2026.11.13-1@sha256:aa6cb33cf4c19c765cefcf48d96176258800870a9a1e930ad126200f9d825139` with pgvector `v0.8.7` (`f37c13f68b57d2c3472b2214fbcff699d6d34876`) | `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream/postgres:16.15-alpine-pgvector0.8.7@sha256:cd15c2e085cc5fb40c6b373c144c43dd82f02c1a18aeda540d4e490aca655ff0` | Ondřej Hlaváček, 2026-11-23 | A fleet workflow builds the pgvector Postgres image, pushes its versioned tag to `agnes-upstream` and verifies the published digest |
| `postgres:16.16-alpine-pgvector0.8.7` | Built from keboola/agnes-fleet `images/postgres-pgvector/Dockerfile` at `948c1219056b37ce16b9d7eca67ab674532a17ee` on `docker.io/library/postgres:16.16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d` (no earlier fleet platform carried Postgres 16.16, so this build used Docker Hub's image by digest directly) with pgvector `v0.8.7` (`f37c13f68b57d2c3472b2214fbcff699d6d34876`) | `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream/postgres:16.16-alpine-pgvector0.8.7@sha256:8bdd012de40b933c98b86e2c155008baefdd295fc9900976864b50fdf39dabf9` | Ondřej Hlaváček, 2026-11-24 | A fleet workflow builds the pgvector Postgres image, pushes its versioned tag to `agnes-upstream` and verifies the published digest |

## References that still break the rule

Existing code is not precedent: these are migrations, not patterns to copy.

| Area | Reference | Where | Pulls from |
|---|---|---|---|
| Instance defaults | `image_repo` default `ghcr.io/keboola/agnes-the-ai-analyst` | `infra/modules/customer-instance/variables.tf` | GHCR |
| Instance defaults | `${AGNES_IMAGE_REPO:-ghcr.io/keboola/agnes-the-ai-analyst}` fallbacks | `docker-compose.prod.yml` (the app, and `computers-runner`, which takes the app's reference through the `agnes-image` anchor so it always runs the app's build), `docker-compose.postgres.yml`, `scripts/ops/agnes-auto-upgrade.sh`, `scripts/ops/agnes-state-applier.sh` | GHCR |
| Instance defaults | `caddy:2-alpine`, `postgres:16-alpine` fallbacks | `docker-compose.yml`, `docker-compose.postgres.yml`, the customer-instance startup script | Docker Hub |
| Instance defaults | `redis:7-alpine` fallback when `redis_image` is unset | the customer-instance startup script (extraction lane) | Docker Hub |
| Instance defaults | Data-app runtime `data-app-python-js:1.6.5_python-3.13_node-24` and `APPS_RUNNER_IMAGE_PREFIX` | `infra/modules/customer-instance/variables.tf`, `app/instance_config.py`, `app/api/data_apps.py`, `docker-compose.yml`, `config/instance.yaml.example` | `keboolapublic.azurecr.io` |
| Build stages | `python:3.13-slim`, `node:22-alpine`, `ghcr.io/astral-sh/uv` | `Dockerfile`, `tests/e2e/Dockerfile.e2e` | Docker Hub, GHCR |
| CI | Smoke and verification pulls of the built image | `.github/workflows/release.yml`, `.github/workflows/image-rich.yml` | GHCR |
| CI | Moving `:daily` and `:standard` on GHCR, and reading the promoted image's build tag and commit for the daily regression's record | `.github/workflows/promote-daily.yml` | GHCR |
| CI | Layer cache of the app image and of its `web` stage (`:stable`, `:web-cache`) imported by the `docker-build` job | `.github/workflows/ci.yml`, `.github/workflows/release.yml` | GHCR |
| CI | `python:3.13-slim` pulled and run directly (wheel install, Docker tests) | `.github/workflows/ci.yml` | Docker Hub |
| CI | Authenticated Docker Hub pre-pull of every `FROM` and compose image | `.github/workflows/release.yml`, `.github/workflows/ci.yml` | Docker Hub |
| CI | Native-runtime release source image and generated `FROM` | `scripts/ci/build_native_runtime_release.py`, `.github/workflows/native-runtime-release.yml` | GHCR |
| Tests | `postgres:16-alpine`, `chrislusf/seaweedfs:latest`, `python:3.12-alpine` | `tests/e2e/docker-compose.e2e.pg.yml`, `tests/e2e/artifacts/docker-compose.yml` | Docker Hub |
| Tests | Data-app runtime and `python:3.13-slim` in Docker tests | `tests/test_data_apps_e2e_docker.py`, `tests/test_chat_docker_provider_daemon.py` | `keboolapublic.azurecr.io`, Docker Hub |
| Tests | `postgres:16-alpine` testcontainer for the Postgres test backend, plus the `testcontainers/ryuk` cleanup container it starts (override: `RYUK_CONTAINER_IMAGE`) | `tests/db_pg/conftest.py` | Docker Hub |
| Tests | `postgres:16-alpine` for the UI end-to-end run | `tests/e2e/ui/test_agents_builder_autonomy_ui.py` | Docker Hub |
| Dev tooling | `postgres:16` in `scripts/bench_memory/cbb/README.md`; `Dockerfile.demo` build example on GHCR | `scripts/bench_memory/cbb/README.md`, `Dockerfile.demo` | Docker Hub, GHCR |
| Dev tooling | `structurizr/structurizr:latest`, `plantuml/plantuml:latest` for the C4 render | `scripts/dev/render_c4.sh` | Docker Hub |
| Overlay | `redis`, `caddy`, `prom/prometheus`, `gcr.io/cadvisor/cadvisor` | `docker-compose.mtier.yml` | Docker Hub, gcr.io |

On-prem installs point the image overrides (`AGNES_IMAGE_REPO`,
`AGNES_CADDY_IMAGE`, `AGNES_POSTGRES_IMAGE`) at whatever registry the customer
uses ([`on-prem-deployment.md`](on-prem-deployment.md)); this page governs the
defaults Agnes ships and the images Keboola runs.
