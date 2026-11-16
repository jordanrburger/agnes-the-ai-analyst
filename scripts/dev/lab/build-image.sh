#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
FLAVOUR=vm
VERSION=""
CLOUD_INIT="$ROOT/app/computer/cloud-init.yaml"
for arg in "$@"; do
    case "$arg" in
        --container) FLAVOUR=container ;;
        --version=*) VERSION="${arg#--version=}" ;;
        --cloud-init=*) CLOUD_INIT="${arg#--cloud-init=}" ;;
        *) echo "usage: build-image.sh [--container] [--version=VERSION] [--cloud-init=PATH]" >&2; exit 2 ;;
    esac
done
[[ -f "$CLOUD_INIT" ]] || { echo "build-image: no cloud-init file at $CLOUD_INIT" >&2; exit 1; }

INCUS=(incus)
if ! incus list >/dev/null 2>&1; then
    INCUS=(sudo incus)
fi

if [[ -z "$VERSION" ]]; then
    VERSION="$(PYTHONPATH="$ROOT" python3 -c 'from app.version import APP_VERSION; print(APP_VERSION)' 2>/dev/null || true)"
fi
if [[ -z "$VERSION" || "$VERSION" == "0.0.0+dev" ]]; then
    VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
fi
[[ -n "$VERSION" ]] || { echo "build-image: cannot resolve the version" >&2; exit 1; }
VERSION="${VERSION//+/_}"

if [[ "$FLAVOUR" == container ]]; then
    NAME=agnes-computer-build-c
    ALIAS="agnes-computer/$VERSION/container"
    INIT_ARGS=(-c security.nesting=true -c security.syscalls.intercept.mknod=true -c security.syscalls.intercept.setxattr=true)
else
    NAME=agnes-computer-build
    ALIAS="agnes-computer/$VERSION"
    INIT_ARGS=(--vm -c limits.cpu=2 -c limits.memory=4GiB -d root,size=20GiB)
fi

"${INCUS[@]}" delete -f "$NAME" >/dev/null 2>&1 || true
trap 'rc=$?; if [[ $rc -ne 0 ]]; then "${INCUS[@]}" delete -f "$NAME" >/dev/null 2>&1 || true; fi' EXIT

timeout 600 "${INCUS[@]}" init images:ubuntu/24.04/cloud "$NAME" "${INIT_ARGS[@]}" \
    -c cloud-init.user-data="$(cat "$CLOUD_INIT")"
timeout 300 "${INCUS[@]}" start "$NAME"

echo "build-image: waiting for the guest agent"
for _ in $(seq 1 120); do
    if timeout 10 "${INCUS[@]}" exec "$NAME" -- true >/dev/null 2>&1; then
        break
    fi
    sleep 5
done

echo "build-image: waiting for cloud-init (the first build takes 15 to 25 minutes)"
status=""
restarts=0
for _ in $(seq 1 360); do
    state="$("${INCUS[@]}" list "$NAME" --format csv -c s 2>/dev/null || true)"
    if [[ "$state" == STOPPED ]]; then
        restarts=$((restarts + 1))
        [[ "$restarts" -le 5 ]] || { echo "build-image: the build instance keeps stopping" >&2; exit 1; }
        echo "build-image: the build instance stopped, starting it again ($restarts)"
        timeout 300 "${INCUS[@]}" start "$NAME" || true
        sleep 20
        continue
    fi
    status="$(timeout 20 "${INCUS[@]}" exec "$NAME" -- cloud-init status 2>/dev/null | sed -n 's/^status: //p' || true)"
    case "$status" in
        done) break ;;
        error|degraded)
            "${INCUS[@]}" exec "$NAME" -- tail -40 /var/log/cloud-init-output.log || true
            echo "build-image: cloud-init ended with status $status" >&2
            exit 1
            ;;
    esac
    sleep 10
done
[[ "$status" == done ]] || { echo "build-image: cloud-init did not finish (last status: ${status:-unknown})" >&2; exit 1; }

"${INCUS[@]}" exec "$NAME" -- cloud-init clean --logs
"${INCUS[@]}" stop "$NAME"
"${INCUS[@]}" config unset "$NAME" cloud-init.user-data
NEXT_ALIAS="agnes-computer-next/${ALIAS#agnes-computer/}"
OLD_FINGERPRINT="$("${INCUS[@]}" image alias list --format csv | awk -F, -v alias="$ALIAS" '$1 == alias {print $2}')"
"${INCUS[@]}" image delete "$NEXT_ALIAS" >/dev/null 2>&1 || true
"${INCUS[@]}" publish "$NAME" --alias "$NEXT_ALIAS"
"${INCUS[@]}" image alias delete "$ALIAS" >/dev/null 2>&1 || true
"${INCUS[@]}" image alias rename "$NEXT_ALIAS" "$ALIAS"
if [[ -n "$OLD_FINGERPRINT" ]]; then
    "${INCUS[@]}" image delete "$OLD_FINGERPRINT" >/dev/null 2>&1 || true
fi
"${INCUS[@]}" delete -f "$NAME"
echo "build-image: published $ALIAS"
