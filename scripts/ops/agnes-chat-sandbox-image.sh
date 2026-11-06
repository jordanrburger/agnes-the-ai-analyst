#!/bin/bash
set -uo pipefail

APP_IMAGE="${1:-}"
SANDBOX_TAG="${2:-agnes-chat-sandbox:latest}"
BASE_IMAGE="${3:-}"
# Path of the build context inside the app image (Dockerfile WORKDIR /app).
CTX_PATH="/app/app/initial_workspace_default/docker-sandbox"
# Not the image's own `agnes.chat-sandbox.contract` label: that one is bumped
# by hand when the filesystem contract changes, so it cannot see an edit that
# only adds a dependency. The context hash sees every edit.
LABEL="agnes.chat-sandbox.source"

# Fingerprint the WHOLE extracted context, not just its Dockerfile: `docker
# build` reads every file in the context, so anything COPY'd in later is
# build-affecting. Hashing one file would let such an edit slip past — the
# helper would report "is current" and leave the sandbox stale across an
# upgrade. Sorted under LC_ALL=C so the digest is order-independent.
context_fingerprint() {
    (
        cd "$1" || return 1
        find . -type f -exec sha256sum {} + </dev/null |
            LC_ALL=C sort |
            sha256sum |
            awk '{print $1}'
    )
}

if [ -z "$APP_IMAGE" ]; then
    echo "usage: agnes-chat-sandbox-image.sh <app-image-ref> [sandbox-tag] [private-base-image@sha256:digest]" >&2
    exit 2
fi

BUNDLE_HELPER="$(dirname "$0")/agnes-native-runtime-bundle.py"
if [ -z "$BASE_IMAGE" ] && [ -f "$BUNDLE_HELPER" ]; then
    python3 "$BUNDLE_HELPER" "$APP_IMAGE" "${2:-}"
    BUNDLE_STATUS=$?
    if [ "$BUNDLE_STATUS" -eq 0 ]; then
        exit 0
    fi
    if [ "$BUNDLE_STATUS" -ne 3 ]; then
        exit 78
    fi
fi

TMP_CTX=$(mktemp -d)
EXTRACT_CID=""
cleanup() {
    rm -rf "$TMP_CTX"
    [ -n "$EXTRACT_CID" ] && docker rm -f "$EXTRACT_CID" >/dev/null 2>&1
    return 0
}
trap cleanup EXIT

EXTRACT_CID=$(docker create "$APP_IMAGE" true 2>/dev/null) || {
    echo "ERROR: cannot create a container from $APP_IMAGE to extract the chat sandbox context" >&2
    exit 1
}
if ! docker cp "$EXTRACT_CID:$CTX_PATH/." "$TMP_CTX/" 2>/dev/null || [ ! -f "$TMP_CTX/Dockerfile" ]; then
    echo "ERROR: $APP_IMAGE carries no chat-sandbox build context at $CTX_PATH" >&2
    echo "       (AGNES_TAG predating the docker chat provider?) — chat will refuse to start" >&2
    exit 1
fi

CLI_ARGS=()
if [ -z "$BASE_IMAGE" ]; then
    BASE_IMAGE=$(sed -n 's/^ARG AGNES_SANDBOX_BASE_IMAGE=//p' "$TMP_CTX/Dockerfile")
fi
if [[ ! "$BASE_IMAGE" =~ ^[^[:space:]]+@sha256:[a-f0-9]{64}$ ]] || [[ "$BASE_IMAGE" == *"://"* ]]; then
    echo "ERROR: sandbox base must be a private image reference pinned by SHA-256" >&2
    exit 2
fi
case "$BASE_IMAGE" in
    docker.io/*|index.docker.io/*|registry-1.docker.io/*)
        echo "ERROR: sandbox base must come from a private registry" >&2
        exit 2
        ;;
esac
BASE_REGISTRY="${BASE_IMAGE%%/*}"
if [[ "$BASE_REGISTRY" != *.* && "$BASE_REGISTRY" != *:* && "$BASE_REGISTRY" != localhost ]]; then
    echo "ERROR: sandbox base must name its private registry" >&2
    exit 2
fi
CLI_ARGS+=(--build-arg "AGNES_SANDBOX_BASE_IMAGE=$BASE_IMAGE")
if [ -f "$TMP_CTX/cli_artifact.py" ]; then
    mkdir "$TMP_CTX/.application-dist"
    docker cp "$EXTRACT_CID:/app/dist/." "$TMP_CTX/.application-dist/" 2>/dev/null || true
    CLI_METADATA=$(python3 "$TMP_CTX/cli_artifact.py" prepare "$TMP_CTX/.application-dist" "$TMP_CTX/cli-wheel") || exit 1
    rm -rf "$TMP_CTX/.application-dist"
    if [ "$CLI_METADATA" != "null" ]; then
        CLI_SHA=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["sha256"])' "$CLI_METADATA") || exit 1
        CLI_NAME=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["filename"])' "$CLI_METADATA") || exit 1
        CLI_VERSION=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["version"])' "$CLI_METADATA") || exit 1
        CLI_ARGS+=(--build-arg "AGNES_CLI_WHEEL_SHA256=$CLI_SHA" --build-arg "AGNES_CLI_WHEEL_FILENAME=$CLI_NAME" --build-arg "AGNES_CLI_WHEEL_VERSION=$CLI_VERSION")
    fi
fi

CONTEXT_HASH=$(context_fingerprint "$TMP_CTX") || exit 1
WANT=$(printf '%s\n%s\n' "$CONTEXT_HASH" "$BASE_IMAGE" | sha256sum | awk '{print $1}')
CLI_ARGS+=(--label "$LABEL=$WANT")
HAVE=$(docker image inspect -f "{{ index .Config.Labels \"$LABEL\" }}" "$SANDBOX_TAG" 2>/dev/null) || HAVE=""
if [ "$WANT" = "$HAVE" ]; then
    echo "chat sandbox image $SANDBOX_TAG is current ($WANT)"
    exit 0
fi

echo "building chat sandbox image $SANDBOX_TAG from $APP_IMAGE ($CTX_PATH)"
if ! docker build "${CLI_ARGS[@]}" -t "$SANDBOX_TAG" "$TMP_CTX"; then
    echo "ERROR: chat sandbox image build failed — chat.provider=docker will refuse to start" >&2
    exit 1
fi
echo "chat sandbox image $SANDBOX_TAG built ($WANT)"
