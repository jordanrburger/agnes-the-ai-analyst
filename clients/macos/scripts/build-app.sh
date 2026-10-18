#!/bin/zsh
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
client_dir="$(cd "$script_dir/.." && pwd)"
repo_dir="$(cd "$client_dir/../.." && pwd)"
bundle_dir="$client_dir/dist/Agnes.app"

rm -rf "$bundle_dir"
mkdir -p "$bundle_dir/Contents/MacOS" "$bundle_dir/Contents/Resources"

swift build --configuration release --product AgnesDesktop --package-path "$client_dir"
bin_dir="$(swift build --configuration release --package-path "$client_dir" --show-bin-path)"
cp "$bin_dir/AgnesDesktop" "$bundle_dir/Contents/MacOS/AgnesDesktop"
cp -R "$bin_dir/AgnesDesktop_AgnesDesktop.bundle" "$bundle_dir/Contents/Resources/"
cp "$client_dir/App/Info.plist" "$bundle_dir/Contents/Info.plist"
cp "$repo_dir/LICENSE" "$bundle_dir/Contents/Resources/LICENSE"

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

echo "Built unsigned app: $bundle_dir"
