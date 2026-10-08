#!/usr/bin/env bash
# Rebuild app/web/static/vendor/world-countries-110m.js.
#
# The artifacts reader host's CSP is `connect-src 'none'`, so an author's
# script cannot `fetch()` a JSON topology at runtime the way a normal D3/
# ECharts map example does. This script downloads world-atlas's 1:110m
# country topology once, at vendoring time, and wraps it as a plain
# `<script>` that assigns the parsed object to a global — so a page loads it
# exactly like every other vendored library here, with no network call from
# inside the sandbox.
#
# NOT a build step for the repository: nothing installs it on deploy,
# nothing runs it in CI. Run manually on the machine of whoever refreshes
# this asset, then commit the output.
set -euo pipefail

VER="2.0.2"
OUT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../app/web/static/vendor" && pwd)"
OUT="$OUT_DIR/world-countries-110m.js"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

curl -sSL -o "$TMP" "https://cdn.jsdelivr.net/npm/world-atlas@${VER}/countries-110m.json"

python3 - "$TMP" "$OUT" "$VER" <<'PY'
import json
import sys

src, dst, ver = sys.argv[1], sys.argv[2], sys.argv[3]
with open(src, encoding="utf-8") as f:
    data = json.load(f)

with open(dst, "w", encoding="utf-8") as f:
    f.write(
        "/*!\n"
        " * world-atlas countries-110m.json, vendored as a plain script.\n"
        f" * @version world-atlas@{ver}\n"
        " * @license ISC\n"
        " * TopoJSON topology of world countries at 1:110m resolution, for\n"
        " * offline use with topojson-client / d3.geoPath / echarts.registerMap\n"
        " * under a connect-src: 'none' CSP. See app/web/static/vendor/LICENSES.md.\n"
        " */\n"
        "window.AGNES_WORLD_110M = "
    )
    json.dump(data, f, separators=(",", ":"))
    f.write(";\n")
PY

echo "wrote $OUT"
