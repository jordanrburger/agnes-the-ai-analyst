#!/usr/bin/env bash
set -euo pipefail

MERMAID_VER="11.17.2"
DOMPURIFY_VER="3.4.16"
ESBUILD_VER="0.28.2"
GLOBAL="__esbuild_esm_mermaid_nm"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$HERE/../../../app/web/static/vendor/mermaid.min.js"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

cp "$HERE/entry.mjs" "$WORK/entry.mjs"
(
  cd "$WORK"
  npm init -y >/dev/null 2>&1
  npm pkg set "overrides.dompurify=${DOMPURIFY_VER}" >/dev/null 2>&1
  npm install --no-save --ignore-scripts \
    "mermaid@${MERMAID_VER}" "dompurify@${DOMPURIFY_VER}" "esbuild@${ESBUILD_VER}" >/dev/null 2>&1
  resolved="$(node -p "require('./node_modules/dompurify/package.json').version")"
  if [ "$resolved" != "$DOMPURIFY_VER" ]; then
    echo "dompurify resolved to $resolved, expected $DOMPURIFY_VER" >&2
    exit 1
  fi
  node_modules/.bin/esbuild --bundle --format=iife --minify --legal-comments=eof \
    --global-name="${GLOBAL}.mermaid" \
    --footer:js="globalThis[\"mermaid\"] = globalThis.${GLOBAL}[\"mermaid\"].default;" \
    entry.mjs --outfile=mermaid.min.js
)

cp "$WORK/mermaid.min.js" "$OUT"
echo "wrote $OUT"
