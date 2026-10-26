#!/usr/bin/env bash
set -uo pipefail

dist="${DESKTOP_DIST:-desktop-dist}"
reason=""
if [ "${MACOS_APP_AVAILABLE:-}" != "true" ]; then
  reason="macos-app: ${MACOS_APP_RESULT:-unknown}"
elif [ ! -f "$dist/Agnes-macOS.json" ]; then
  reason="macos-app: ${MACOS_APP_RESULT:-unknown}, artifact not downloaded"
else
  mismatch=$(python3 -I - "$dist" <<'PY'
import hashlib
import json
import os
import sys

dist = sys.argv[1]
expected_files = {
    "arm64": "Agnes-macOS-arm64.zip",
    "x86_64": "Agnes-macOS-x86_64.zip",
    "lite": "Agnes-macOS-lite.zip",
}
try:
    with open(os.path.join(dist, "Agnes-macOS.json"), encoding="utf-8") as handle:
        variants = json.load(handle)["variants"]
    if set(variants) != set(expected_files):
        print("variants are not exactly arm64, x86_64 and lite")
        sys.exit(0)
    for variant, filename in expected_files.items():
        entry = variants[variant]
        path = os.path.join(dist, filename)
        if entry["file"] != filename or not os.path.isfile(path):
            print(f"{variant}: {filename} is missing")
            sys.exit(0)
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != entry["sha256"] or os.path.getsize(path) != entry["size"]:
            print(f"{variant}: {filename} does not match its metadata")
            sys.exit(0)
except (OSError, ValueError, KeyError, TypeError, AttributeError):
    print("metadata is unreadable")
PY
  )
  if [ -n "$mismatch" ]; then
    reason="macos-app: ${MACOS_APP_RESULT:-unknown}, ${mismatch}"
  fi
fi

if [ -z "$reason" ]; then
  echo "in_image=true" >> "$GITHUB_OUTPUT"
  cat "$dist/Agnes-macOS.json"
  exit 0
fi

rm -rf "$dist"
echo "in_image=false" >> "$GITHUB_OUTPUT"
if [ "${OFFICIAL:-}" = "true" ]; then
  echo "::warning::Official image published WITHOUT the macOS app (${reason})"
  echo "Official image published WITHOUT the macOS app (${reason})" >> "$GITHUB_STEP_SUMMARY"
else
  echo "This image carries no macOS app (${reason})"
fi
