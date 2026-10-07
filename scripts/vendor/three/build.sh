#!/usr/bin/env bash
# Rebuild app/web/static/vendor/three.iife.min.js.
#
# Upstream Three.js has shipped no UMD/IIFE build since r161 (ES modules
# only), so this repo builds its own single-file classic-script bundle the
# same way scripts/vendor/codemirror/build.sh does: pin exact versions,
# bundle a tiny entry file with esbuild, commit the output verbatim. NOT a
# build step for the repository — nothing installs it on deploy or runs it
# in CI. Run manually on the machine of whoever upgrades Three.js.
set -euo pipefail

THREE_VER="0.186.1"
ESBUILD_VER="0.28.2"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$HERE/../../../app/web/static/vendor/three.iife.min.js"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

cp "$HERE/entry.mjs" "$WORK/entry.mjs"
(
  cd "$WORK"
  npm init -y >/dev/null 2>&1
  npm install --no-save --ignore-scripts "three@${THREE_VER}" "esbuild@${ESBUILD_VER}" >/dev/null 2>&1
  node_modules/.bin/esbuild --bundle --format=iife --global-name=THREE --minify \
    entry.mjs --outfile=three.iife.min.js
)

cp "$WORK/three.iife.min.js" "$OUT"
echo "wrote $OUT"
