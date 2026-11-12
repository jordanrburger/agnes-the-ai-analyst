#!/bin/zsh
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"

version=""
build_id=""
source_sha=""
out_dir=""
while (( $# > 0 )); do
  case "$1" in
    --version) version="${2:-}"; shift ;;
    --build-id) build_id="${2:-}"; shift ;;
    --source-sha) source_sha="${2:-}"; shift ;;
    --out) out_dir="${2:-}"; shift ;;
    *) echo "usage: package-app.sh --version X.Y.Z --build-id YYYY.MM.RUN_ID --source-sha SHA --out DIR" >&2; exit 2 ;;
  esac
  shift
done

if [[ -z "$version" || -z "$build_id" || -z "$source_sha" || -z "$out_dir" ]]; then
  echo "error: --version, --build-id, --source-sha and --out are all required" >&2
  exit 2
fi
if [[ ! "$build_id" =~ '^[0-9]{4}\.[0-9]{2}\.[0-9]+$' ]]; then
  echo "error: build id '$build_id' is not YYYY.MM.RUN_ID" >&2
  exit 2
fi
if [[ ! "$source_sha" =~ '^[0-9a-f]{40}$' ]]; then
  echo "error: source sha '$source_sha' is not a full commit SHA" >&2
  exit 2
fi

run_id="${build_id##*.}"
bundle_version="$(( run_id / 1000000 )).$(( run_id % 1000000 ))"

stage_dir="$(mktemp -d)"
trap 'rm -rf "$stage_dir"' EXIT
runtime_dir="$stage_dir/cli-runtime"

sign_variant() {
  "$script_dir/sign-adhoc.sh" "$1"
}

package_variant() {
  local variant="$1"
  local bundle="$stage_dir/$variant/Agnes.app"
  local build_args=(--universal --version "$version" --bundle-version "$bundle_version" --skip-signing --bundle-dir "$bundle")
  case "$variant" in
    lite) build_args+=(--no-cli-runtime) ;;
    *) build_args+=(--cli-runtime-from "$runtime_dir" --cli-arch "$variant") ;;
  esac
  "$script_dir/build-app.sh" "${build_args[@]}"

  local executable="$bundle/Contents/MacOS/AgnesDesktop"
  lipo -info "$executable"
  local architectures="$(lipo -archs "$executable")"
  local required
  for required in arm64 x86_64; do
    if [[ " $architectures " != *" $required "* ]]; then
      echo "error: $executable lacks $required (has: $architectures)" >&2
      exit 1
    fi
  done

  sign_variant "$bundle"
  "$script_dir/smoke-cli.sh" "$bundle" --expect "$variant"

  local zip_path="$out_dir/Agnes-macOS-$variant.zip"
  rm -f "$zip_path"
  ditto -c -k --keepParent "$bundle" "$zip_path"
  local unpacked_kib="$(du -sk "$bundle" | cut -f1)"
  echo "$variant: zip $(stat -f %z "$zip_path") bytes; unpacked $(( unpacked_kib * 1024 )) bytes"
  rm -rf "$stage_dir/$variant"
}

mkdir -p "$out_dir"
rm -f "$out_dir"/Agnes-macOS-{arm64,x86_64,lite}.zip "$out_dir/Agnes-macOS.json"

"$script_dir/build-cli-runtime.sh" --out "$runtime_dir" --app-version "$version" --build-id "$build_id"

for variant in arm64 x86_64 lite; do
  package_variant "$variant"
done

min_macos="$(plutil -extract LSMinimumSystemVersion raw "$script_dir/../App/Info.plist")"

entries=()
for variant in arm64 x86_64 lite; do
  zip_path="$out_dir/Agnes-macOS-$variant.zip"
  entries+=("$variant" "$(basename "$zip_path")" "$(shasum -a 256 "$zip_path" | cut -d' ' -f1)" "$(stat -f %z "$zip_path")")
done

python3 -I -c '
import json, sys
version, build_id, bundle_version, source_sha, min_macos, path, *flat = sys.argv[1:]
architectures = {"arm64": ["arm64"], "x86_64": ["x86_64"], "lite": ["arm64", "x86_64"]}
variants = {}
for index in range(0, len(flat), 4):
    variant, file, sha256, size = flat[index : index + 4]
    variants[variant] = {
        "file": file,
        "sha256": sha256,
        "size": int(size),
        "architectures": architectures[variant],
        "bundled_cli": variant != "lite",
    }
document = {
    "version": version,
    "build_id": build_id,
    "bundle_version": bundle_version,
    "source_sha": source_sha,
    "min_macos": min_macos,
    "variants": variants,
}
with open(path, "w", encoding="utf-8") as handle:
    json.dump(document, handle, indent=2)
    handle.write("\n")
' "$version" "$build_id" "$bundle_version" "$source_sha" "$min_macos" "$out_dir/Agnes-macOS.json" "${entries[@]}"

cat "$out_dir/Agnes-macOS.json"
