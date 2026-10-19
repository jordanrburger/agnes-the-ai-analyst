#!/bin/zsh
set -euo pipefail

bundle_dir=""
expect=""
while (( $# > 0 )); do
  case "$1" in
    --expect) expect="${2:-}"; shift ;;
    -*) echo "usage: smoke-cli.sh PATH/TO/Agnes.app [--expect arm64|x86_64|both|lite]" >&2; exit 2 ;;
    *) bundle_dir="$1" ;;
  esac
  shift
done
if [[ -z "$bundle_dir" || ! -d "$bundle_dir" ]]; then
  echo "usage: smoke-cli.sh PATH/TO/Agnes.app [--expect arm64|x86_64|both|lite]" >&2
  exit 2
fi
if [[ -z "$expect" ]]; then
  expect="both"
fi
case "$expect" in
  arm64|x86_64|both|lite) ;;
  *) echo "error: --expect must be arm64, x86_64, both or lite" >&2; exit 2 ;;
esac

cli_dir="$bundle_dir/Contents/Resources/cli"
launcher="$cli_dir/bin/agnes"
info_plist="$bundle_dir/Contents/Info.plist"

smoke_dir="$(mktemp -d)"
trap 'rm -rf "$smoke_dir"' EXIT

fingerprint() {
  (cd "$bundle_dir" && find . -type f -print0 | sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -d' ' -f1)
}

app_architectures="$(lipo -archs "$bundle_dir/Contents/MacOS/AgnesDesktop")"
for required in arm64 x86_64; do
  if [[ " $app_architectures " != *" $required "* ]]; then
    echo "error: the app executable lacks $required (has: $app_architectures)" >&2
    exit 1
  fi
done

if [[ "$expect" == "lite" ]]; then
  if plutil -extract AgnesBundledCLI raw "$info_plist" >/dev/null 2>&1; then
    echo "error: the light app declares a bundled CLI" >&2
    exit 1
  fi
  if [[ -e "$cli_dir" ]]; then
    echo "error: the light app carries $cli_dir" >&2
    exit 1
  fi
  codesign --verify --deep --strict "$bundle_dir"
  echo "smoke ok: lite (no bundled CLI, both app architectures, signature valid)"
  exit 0
fi

if [[ "$(plutil -extract AgnesBundledCLI raw "$info_plist" 2>/dev/null || true)" != "true" ]]; then
  echo "error: the app does not declare a bundled CLI" >&2
  exit 1
fi
if [[ ! -x "$launcher" ]]; then
  echo "error: $launcher is missing or not executable" >&2
  exit 1
fi

if [[ "$expect" == "both" ]]; then
  present=(arm64 x86_64)
else
  present=("$expect")
fi
absent=()
for arch in arm64 x86_64; do
  if [[ ! " ${present[*]} " == *" $arch "* ]]; then
    absent+=("$arch")
  fi
done
for arch in $present; do
  if [[ ! -x "$cli_dir/$arch/bin/python3" ]]; then
    echo "error: the $arch tree is missing from this app" >&2
    exit 1
  fi
done
for arch in $absent; do
  if [[ -e "$cli_dir/$arch" ]]; then
    echo "error: this app should not carry the $arch tree" >&2
    exit 1
  fi
done

host_arch="$(uname -m)"
runnable=()
if [[ "$host_arch" == "arm64" ]]; then
  runnable=(arm64)
  if arch -x86_64 /usr/bin/true 2>/dev/null; then
    runnable+=(x86_64)
  else
    echo "error: this arm64 host cannot run x86_64 code (install Rosetta: softwareupdate --install-rosetta --agree-to-license)" >&2
    exit 1
  fi
else
  runnable=(x86_64)
  echo "warning: the arm64 runtime cannot be exercised on this $host_arch host" >&2
fi

run_as() {
  local arch="$1"
  shift
  local prefix=()
  if [[ "$host_arch" == "arm64" ]]; then
    prefix=(arch "-$arch")
  fi
  env AGNES_CONFIG_DIR="$smoke_dir/config-$arch" AGNES_NO_UPDATE_CHECK=1 NO_COLOR=1 "${prefix[@]}" "$@"
}

before="$(fingerprint)"

for arch in $present; do
  if [[ " ${runnable[*]} " != *" $arch "* ]]; then
    continue
  fi
  mkdir -p "$smoke_dir/config-$arch"

  run_as "$arch" "$launcher" --version
  status_json="$(run_as "$arch" "$launcher" auth status --json)"
  python3 -I -c '
import json, sys
payload = json.loads(sys.argv[1])
assert payload["signed_in"] is False, payload
' "$status_json"

  tree="$cli_dir/$arch"
  python_arch="$(run_as "$arch" "$tree/bin/python3" -I -B -c 'import platform; print(platform.machine())')"
  if [[ "$python_arch" != "$arch" ]]; then
    echo "error: the $arch tree ran as $python_arch" >&2
    exit 1
  fi
  run_as "$arch" "$tree/bin/python3" -I -B -c 'import ssl, cryptography, duckdb, numpy, pyarrow'

  marker_arch="$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["arch"])' "$tree/agnes-app-bundle.json")"
  if [[ "$marker_arch" != "$arch" ]]; then
    echo "error: $tree/agnes-app-bundle.json says $marker_arch" >&2
    exit 1
  fi
  echo "smoke ok: $arch"
done

for arch in $absent; do
  if [[ " ${runnable[*]} " != *" $arch "* ]]; then
    continue
  fi
  mkdir -p "$smoke_dir/config-$arch"
  if diagnostic="$(run_as "$arch" "$launcher" --version 2>&1 >/dev/null)"; then
    echo "error: the launcher ran as $arch although this app carries no $arch tree" >&2
    exit 1
  fi
  if [[ "$diagnostic" != *"Download the"* && "$diagnostic" != *"Rosetta"* ]]; then
    echo "error: running this app as $arch gave no wrong-architecture explanation: $diagnostic" >&2
    exit 1
  fi
  echo "smoke ok: running as $arch explains the mismatch: $diagnostic"
done

after="$(fingerprint)"
if [[ "$before" != "$after" ]]; then
  echo "error: running the bundled CLI changed files inside the app bundle" >&2
  exit 1
fi
codesign --verify --deep --strict "$bundle_dir"
echo "bundle unchanged and signature valid after the smoke run"
