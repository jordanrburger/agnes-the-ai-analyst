#!/usr/bin/env bash
# Rebuild app/web/static/vendor/codemirror.min.js.
#
# This is NOT a build step for the repository. Nothing installs it on
# deploy, nothing runs it in CI, and an on-prem host never sees it — the
# bundle is committed verbatim like every other file in static/vendor/, so
# a fresh deployment needs no asset pipeline and no egress. This script
# runs once, on the machine of whoever upgrades CodeMirror.
#
# Every version below is EXACT on purpose: the output is committed and
# tests/test_vendor_codemirror_bundle.py re-runs this script and compares
# byte for byte, so a floating range would make that comparison fail the
# day any dependency published.
set -euo pipefail

CM_STATE=6.7.5
CM_VIEW=6.43.12
CM_COMMANDS=6.11.1
CM_LANGUAGE=6.12.4
CM_LANG_MARKDOWN=6.5.2
LEZER_HIGHLIGHT=1.2.3
ESBUILD=0.28.2

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="${1:-$here/../../../app/web/static/vendor/codemirror.min.js}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp "$here/entry.mjs" "$work/entry.mjs"
cd "$work"
npm install --no-save --no-audit --no-fund --silent \
  "@codemirror/state@$CM_STATE" \
  "@codemirror/view@$CM_VIEW" \
  "@codemirror/commands@$CM_COMMANDS" \
  "@codemirror/language@$CM_LANGUAGE" \
  "@codemirror/lang-markdown@$CM_LANG_MARKDOWN" \
  "@lezer/highlight@$LEZER_HIGHLIGHT" >/dev/null

npx --yes "esbuild@$ESBUILD" entry.mjs \
  --bundle \
  --format=iife \
  --global-name=AgnesCodeMirror \
  --minify \
  --target=es2019 \
  --legal-comments=none \
  --outfile=bundle.js >/dev/null

mkdir -p "$(dirname "$out")"
cp bundle.js "$out"
echo "wrote $out"
