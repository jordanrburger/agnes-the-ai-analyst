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
# tests/test_issue_comment_editor.py re-runs this script and compares
# byte for byte, so a floating range would make that comparison fail the
# day any dependency published.
set -euo pipefail

# EVERY package in the closure, not just the six this entry imports.
# `npm install` with no lockfile resolves anything not named here through a
# `^` range, so pinning only the direct ones left the output free to change
# the day any transitive dependency published — which is exactly what the
# byte-for-byte comparison below would then report as a mismatch, with no way
# to tell dependency drift from a tampered artifact.
PINS=(
  "@codemirror/autocomplete@6.20.3"
  "@codemirror/commands@6.11.1"
  "@codemirror/lang-css@6.3.1"
  "@codemirror/lang-html@6.4.12"
  "@codemirror/lang-javascript@6.2.5"
  "@codemirror/lang-markdown@6.5.2"
  "@codemirror/language@6.12.4"
  "@codemirror/lint@6.9.7"
  "@codemirror/state@6.7.5"
  "@codemirror/view@6.43.12"
  "@lezer/common@1.5.2"
  "@lezer/css@1.3.7"
  "@lezer/highlight@1.2.3"
  "@lezer/html@1.3.13"
  "@lezer/javascript@1.5.5"
  "@lezer/lr@1.4.10"
  "@lezer/markdown@1.7.2"
  "@marijn/find-cluster-break@1.0.4"
  "crelt@1.0.7"
  "style-mod@4.1.4"
  "w3c-keyname@2.2.8"
)
ESBUILD=0.28.2

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="${1:-$here/../../../app/web/static/vendor/codemirror.min.js}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp "$here/entry.mjs" "$work/entry.mjs"
cd "$work"
npm install --no-save --no-audit --no-fund --silent "${PINS[@]}" >/dev/null

# Anything npm pulled in that is NOT pinned above would make the next run
# non-reproducible, so say so here rather than let a future digest mismatch
# be the first anyone hears of it.
node -e '
const fs = require("fs"), path = require("path");
const want = new Set(process.argv.slice(1));
const got = [];
(function walk(dir) {
  for (const name of fs.readdirSync(dir)) {
    const p = path.join(dir, name);
    if (name.startsWith("@")) { walk(p); continue; }
    const j = path.join(p, "package.json");
    if (fs.existsSync(j)) { const m = JSON.parse(fs.readFileSync(j)); got.push(m.name + "@" + m.version); }
  }
})("node_modules");
const extra = got.filter(function (g) { return !want.has(g); });
if (extra.length) {
  console.error("unpinned packages in the install tree: " + extra.join(", "));
  console.error("add them to PINS in build.sh, then rebuild.");
  process.exit(1);
}
' "${PINS[@]}"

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
