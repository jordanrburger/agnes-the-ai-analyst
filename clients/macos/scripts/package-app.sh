#!/bin/zsh
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
client_dir="$(cd "$script_dir/.." && pwd)"
bundle_dir="$client_dir/dist/Agnes.app"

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

"$script_dir/build-app.sh" --universal --version "$version" --bundle-version "$bundle_version" --build-id "$build_id"

executable="$bundle_dir/Contents/MacOS/AgnesDesktop"
lipo -info "$executable"
architectures="$(lipo -archs "$executable")"
for required in arm64 x86_64; do
  if [[ " $architectures " != *" $required "* ]]; then
    echo "error: $executable lacks $required (has: $architectures)" >&2
    exit 1
  fi
done

"$script_dir/smoke-cli.sh" "$bundle_dir"

min_macos="$(plutil -extract LSMinimumSystemVersion raw "$bundle_dir/Contents/Info.plist")"

mkdir -p "$out_dir"
zip_path="$out_dir/Agnes-macOS.zip"
rm -f "$zip_path"
ditto -c -k --keepParent "$bundle_dir" "$zip_path"

sha256="$(shasum -a 256 "$zip_path" | cut -d' ' -f1)"
size="$(stat -f %z "$zip_path")"
unpacked_kib="$(du -sk "$bundle_dir" | cut -f1)"
echo "Zip size: $size bytes; unpacked: $(( unpacked_kib * 1024 )) bytes"

python3 -I -c '
import json, sys
version, build_id, bundle_version, source_sha, sha256, size, architectures, min_macos, path = sys.argv[1:]
document = {
    "version": version,
    "build_id": build_id,
    "bundle_version": bundle_version,
    "source_sha": source_sha,
    "sha256": sha256,
    "size": int(size),
    "architectures": sorted(architectures.split()),
    "min_macos": min_macos,
}
with open(path, "w", encoding="utf-8") as handle:
    json.dump(document, handle, indent=2)
    handle.write("\n")
' "$version" "$build_id" "$bundle_version" "$source_sha" "$sha256" "$size" "$architectures" "$min_macos" "$out_dir/Agnes-macOS.json"

cat "$out_dir/Agnes-macOS.json"
