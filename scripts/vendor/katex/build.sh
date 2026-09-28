#!/usr/bin/env bash
# Rebuild the three vendored KaTeX assets:
#   app/web/static/vendor/katex.min.js
#   app/web/static/vendor/katex-auto-render.min.js
#   app/web/static/vendor/katex.min.css        (rewritten, fonts inlined)
#
# The artifacts reader host's CSP is `font-src data:` only — no `https:` — so
# KaTeX's stock stylesheet, which points `@font-face src` at relative
# `fonts/*.woff2` (and `.woff`/`.ttf` fallbacks) URLs, cannot load a single
# glyph as shipped. This script rewrites the stylesheet in place: every
# `@font-face` keeps only its `woff2` source, inlined as a `data:` URI, and
# the `woff`/`truetype` fallback sources are dropped (nothing under
# `font-src: data:` could ever reach them anyway).
#
# NOT a build step for the repository. Run manually on the machine of
# whoever upgrades KaTeX, then commit the three outputs.
set -euo pipefail

# Pinned >= 0.16.21 -- GHSA-cg87-wmx4-v546 (XSS via untrusted TeX macro
# expansion) is fixed there; do not downgrade below it.
KATEX_VER="0.18.9"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$HERE/../../../app/web/static/vendor"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

(
  cd "$WORK"
  npm init -y >/dev/null 2>&1
  npm install --no-save --ignore-scripts "katex@${KATEX_VER}" >/dev/null 2>&1
)

cp "$WORK/node_modules/katex/dist/katex.min.js" "$OUT_DIR/katex.min.js"
cp "$WORK/node_modules/katex/dist/contrib/auto-render.min.js" "$OUT_DIR/katex-auto-render.min.js"

python3 - "$WORK/node_modules/katex/dist/katex.min.css" "$WORK/node_modules/katex/dist/fonts" \
  "$OUT_DIR/katex.min.css" "$KATEX_VER" <<'PY'
import base64
import re
import sys

css_path, fonts_dir, out_path, ver = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
with open(css_path, encoding="utf-8") as f:
    css = f.read()

FACE_RE = re.compile(r"@font-face\{([^}]*)\}")
# The last declaration in a minified rule has no trailing `;` before `}`.
SRC_RE = re.compile(r"src:(.*?)(;|$)")
WOFF2_RE = re.compile(r'url\(fonts/([^)]+\.woff2)\)\s*format\("woff2"\)')


def rewrite_face(match: re.Match) -> str:
    body = match.group(1)
    src_match = SRC_RE.search(body)
    if not src_match:
        return match.group(0)
    woff2_match = WOFF2_RE.search(src_match.group(1))
    if not woff2_match:
        raise SystemExit(f"no woff2 source found in: {body[:120]}")
    font_file = woff2_match.group(1)
    with open(f"{fonts_dir}/{font_file}", "rb") as font_f:
        b64 = base64.b64encode(font_f.read()).decode("ascii")
    new_src = f'src:url(data:font/woff2;base64,{b64}) format("woff2")'
    new_body = body[: src_match.start()] + new_src + body[src_match.end(1) :]
    return "@font-face{" + new_body + "}"


css = FACE_RE.sub(rewrite_face, css)
header = (
    "/*!\n"
    f" * KaTeX v{ver} stylesheet, fonts inlined as data: URIs (agnes artifacts\n"
    " * host CSP: font-src data: only, no https:). See LICENSES.md.\n"
    " * Original: https://cdn.jsdelivr.net/npm/katex@%s/dist/katex.min.css\n"
    " */\n" % ver
)
with open(out_path, "w", encoding="utf-8") as f:
    f.write(header + css)
PY

echo "wrote $OUT_DIR/katex.min.js"
echo "wrote $OUT_DIR/katex-auto-render.min.js"
echo "wrote $OUT_DIR/katex.min.css"
