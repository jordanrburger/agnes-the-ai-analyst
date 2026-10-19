#!/bin/zsh
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
client_dir="$(cd "$script_dir/.." && pwd)"
repo_dir="$(cd "$client_dir/../.." && pwd)"
bundle_dir="$client_dir/dist/Agnes.app"

universal=0
short_version=""
bundle_version=""
build_id=""
with_cli_runtime=1
while (( $# > 0 )); do
  case "$1" in
    --universal) universal=1 ;;
    --version) short_version="${2:-}"; shift ;;
    --bundle-version) bundle_version="${2:-}"; shift ;;
    --build-id) build_id="${2:-}"; shift ;;
    --no-cli-runtime) with_cli_runtime=0 ;;
    *) echo "usage: build-app.sh [--universal] [--version X.Y.Z] [--bundle-version N[.N[.N]]] [--build-id YYYY.MM.RUN_ID | --no-cli-runtime]" >&2; exit 2 ;;
  esac
  shift
done

if (( with_cli_runtime )) && [[ -z "$build_id" ]]; then
  echo "error: --build-id is required to bundle the CLI runtime; pass --no-cli-runtime for a fast build without it" >&2
  exit 2
fi

version_pattern='^[0-9]+(\.[0-9]+){0,2}$'
for value in "$short_version" "$bundle_version"; do
  if [[ -n "$value" && ! "$value" =~ $version_pattern ]]; then
    echo "error: '$value' is not one to three period-separated integers" >&2
    exit 2
  fi
done

if grep -rn "Bundle.module" "$client_dir/Sources"; then
  echo "error: use AgnesTheme.resourceURL, not Bundle.module: a CI-built Bundle.module looks for resources at the app root and in the build machine's folder, so the shipped app crashes on launch" >&2
  exit 1
fi

rm -rf "$bundle_dir"
mkdir -p "$bundle_dir/Contents/MacOS" "$bundle_dir/Contents/Resources"

if (( universal )); then
  slices=()
  for triple in arm64-apple-macosx14.0 x86_64-apple-macosx14.0; do
    scratch="$client_dir/.build/universal-$triple"
    swift build --configuration release --product AgnesDesktop --package-path "$client_dir" --triple "$triple" --scratch-path "$scratch"
    slice_dir="$(swift build --configuration release --package-path "$client_dir" --triple "$triple" --scratch-path "$scratch" --show-bin-path)"
    slices+=("$slice_dir/AgnesDesktop")
    bin_dir="$slice_dir"
  done
  lipo -create "${slices[@]}" -output "$bundle_dir/Contents/MacOS/AgnesDesktop"
else
  swift build --configuration release --product AgnesDesktop --package-path "$client_dir"
  bin_dir="$(swift build --configuration release --package-path "$client_dir" --show-bin-path)"
  cp "$bin_dir/AgnesDesktop" "$bundle_dir/Contents/MacOS/AgnesDesktop"
fi
cp -R "$bin_dir/AgnesDesktop_AgnesDesktop.bundle" "$bundle_dir/Contents/Resources/"
cp "$client_dir/App/Info.plist" "$bundle_dir/Contents/Info.plist"
cp "$repo_dir/LICENSE" "$bundle_dir/Contents/Resources/LICENSE"

if [[ -n "$short_version" ]]; then
  plutil -replace CFBundleShortVersionString -string "$short_version" "$bundle_dir/Contents/Info.plist"
fi
if [[ -n "$bundle_version" ]]; then
  plutil -replace CFBundleVersion -string "$bundle_version" "$bundle_dir/Contents/Info.plist"
fi

if (( with_cli_runtime )); then
  runtime_app_version="$(plutil -extract CFBundleShortVersionString raw "$bundle_dir/Contents/Info.plist")"
  "$script_dir/build-cli-runtime.sh" --out "$bundle_dir/Contents/Resources/cli" --app-version "$runtime_app_version" --build-id "$build_id"
  plutil -insert AgnesBundledCLI -bool true "$bundle_dir/Contents/Info.plist"
fi

icon_master="$client_dir/App/AppIcon-1024.png"
work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
iconset="$work_dir/AppIcon.iconset"
mkdir -p "$iconset"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$icon_master" --out "$iconset/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double" "$icon_master" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil --convert icns "$iconset" --output "$bundle_dir/Contents/Resources/AppIcon.icns"

macho_list="$work_dir/macho.list"
python3 -I "$script_dir/list_macho.py" "$bundle_dir" > "$macho_list"
while IFS= read -r -d '' macho; do
  codesign --force --sign - "$macho"
done < "$macho_list"
codesign --force --sign - "$bundle_dir"
codesign --verify --deep --strict "$bundle_dir"

echo "Built app (ad-hoc signed, not Developer ID signed): $bundle_dir"
