#!/bin/zsh
set -euo pipefail

bundle_dir="${1:-}"
if [[ -z "$bundle_dir" || ! -d "$bundle_dir" ]]; then
  echo "usage: smoke-cli.sh PATH/TO/Agnes.app" >&2
  exit 2
fi

launcher="$bundle_dir/Contents/Resources/cli/bin/agnes"
cli_dir="$bundle_dir/Contents/Resources/cli"
if [[ ! -x "$launcher" ]]; then
  echo "error: $launcher is missing or not executable" >&2
  exit 1
fi

smoke_dir="$(mktemp -d)"
trap 'rm -rf "$smoke_dir"' EXIT

fingerprint() {
  (cd "$bundle_dir" && find . -type f -print0 | sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -d' ' -f1)
}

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

before="$(fingerprint)"

for arch in $runnable; do
  config_dir="$smoke_dir/config-$arch"
  mkdir -p "$config_dir"
  prefix=()
  if [[ "$arch" == "x86_64" && "$host_arch" == "arm64" ]]; then
    prefix=(arch -x86_64)
  fi
  run() {
    env AGNES_CONFIG_DIR="$config_dir" AGNES_NO_UPDATE_CHECK=1 NO_COLOR=1 "${prefix[@]}" "$@"
  }

  run "$launcher" --version
  status_json="$(run "$launcher" auth status --json)"
  python3 -I -c '
import json, sys
payload = json.loads(sys.argv[1])
assert payload["signed_in"] is False, payload
' "$status_json"

  tree="$cli_dir/$arch"
  python_arch="$(run "$tree/bin/python3" -I -B -c 'import platform; print(platform.machine())')"
  if [[ "$python_arch" != "$arch" ]]; then
    echo "error: the $arch tree ran as $python_arch" >&2
    exit 1
  fi
  run "$tree/bin/python3" -I -B -c 'import ssl, cryptography, duckdb, numpy, pyarrow'

  marker_arch="$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["arch"])' "$tree/agnes-app-bundle.json")"
  if [[ "$marker_arch" != "$arch" ]]; then
    echo "error: $tree/agnes-app-bundle.json says $marker_arch" >&2
    exit 1
  fi
  echo "smoke ok: $arch"
done

after="$(fingerprint)"
if [[ "$before" != "$after" ]]; then
  echo "error: running the bundled CLI changed files inside the app bundle" >&2
  exit 1
fi
codesign --verify --deep --strict "$bundle_dir"
echo "bundle unchanged and signature valid after the smoke run"
