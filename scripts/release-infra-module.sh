#!/usr/bin/env bash
#
# Publish infra/modules/customer-instance as an infra-v* tag whose commit holds
# only the module. Consumers that add &depth=1 fetch ~600 KB instead of cloning
# the whole repository; the tree keeps the module at its original path, so an
# existing //infra/modules/customer-instance pin keeps resolving unchanged.

set -euo pipefail

readonly MODULE_PATH="${AGNES_INFRA_MODULE_PATH:-infra/modules/customer-instance}"
readonly REMOTE="${AGNES_INFRA_REMOTE:-origin}"

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
Usage: ${0##*/} <infra-vX.Y.Z> [source-commit] [--dry-run]

  source-commit  commit whose module tree to publish (default: ${REMOTE}/main)
  --dry-run      build the commit locally, report it, push nothing
EOF
}

TAG=""
SOURCE=""
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    -*) die "unknown flag: $arg" ;;
    *)
      if [ -z "$TAG" ]; then
        TAG="$arg"
      elif [ -z "$SOURCE" ]; then
        SOURCE="$arg"
      else
        die "unexpected argument: $arg"
      fi
      ;;
  esac
done

[ -n "$TAG" ] || {
  usage >&2
  exit 1
}
[[ "$TAG" =~ ^infra-v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "tag must look like infra-vX.Y.Z, got '$TAG'"

git fetch --quiet "$REMOTE" main
SOURCE="${SOURCE:-${REMOTE}/main}"
SRC=$(git rev-parse --verify --quiet "${SOURCE}^{commit}") || die "'${SOURCE}' is not a commit"
git merge-base --is-ancestor "$SRC" "${REMOTE}/main" \
  || die "${SRC} is not reachable from ${REMOTE}/main — publish a module tree that landed on main"
TREE=$(git rev-parse --verify --quiet "${SRC}:${MODULE_PATH}") || die "no ${MODULE_PATH} at ${SRC}"

# Rebuild the enclosing directories so the published commit exposes the module
# at MODULE_PATH rather than at the repository root.
tree="$TREE"
path="$MODULE_PATH"
while [ -n "$path" ]; do
  tree=$(printf '040000 tree %s\t%s\n' "$tree" "${path##*/}" | git mktree)
  case "$path" in
    */*) path="${path%/*}" ;;
    *) path="" ;;
  esac
done

# Read the tag from the remote through a scratch ref. Fetching it onto
# refs/tags/<TAG> would refuse to overwrite a local tag of the same name and
# then compare against that stale local object instead of what is published.
readonly CHECK_REF="refs/agnes-module-publish-check"
if git ls-remote --exit-code --tags "$REMOTE" "refs/tags/${TAG}" >/dev/null 2>&1; then
  git fetch --quiet --force "$REMOTE" "refs/tags/${TAG}:${CHECK_REF}"
  published=$(git rev-parse --verify --quiet "${CHECK_REF}^{tree}" || true)
  git update-ref -d "$CHECK_REF" 2>/dev/null || true
  [ "$published" = "$tree" ] \
    && {
      printf '%s already publishes this exact module tree — nothing to do.\n' "$TAG"
      exit 0
    }
  die "${TAG} already exists and publishes a different module tree — release tags never move"
fi

COMMIT=$(git commit-tree "$tree" -p "$SRC" -m "${MODULE_PATH##*/} terraform module ${TAG}

Module tree taken from ${SRC}.")

if [ "$DRY_RUN" = 1 ]; then
  printf 'dry run: %s would publish tree %s as %s\n' "$COMMIT" "$tree" "$TAG"
  exit 0
fi

git push "$REMOTE" "${COMMIT}:refs/tags/${TAG}"

# The published tree carries no .github/workflows, so pushing this tag starts
# no workflow run of its own — propagation has to be asked for by name.
propagated="propagate-infra-tag.yml still has to run: gh workflow run propagate-infra-tag.yml -f tag=${TAG}"
if command -v gh >/dev/null 2>&1 && gh workflow run propagate-infra-tag.yml -f "tag=${TAG}" 2>/dev/null; then
  propagated="Dispatched propagate-infra-tag.yml for ${TAG}."
fi

cat <<EOF

Published ${TAG} (module tree ${tree} from ${SRC}).

${propagated}

Consume it with:

  source = "github.com/keboola/agnes-the-ai-analyst//${MODULE_PATH}?ref=${TAG}&depth=1"

Without &depth=1 the pin still resolves — it just clones the full repository.
EOF
