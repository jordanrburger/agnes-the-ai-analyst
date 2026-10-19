#!/usr/bin/env bash
set -uo pipefail

dist="${DESKTOP_DIST:-desktop-dist}"
reason=""
if [ "${MACOS_APP_AVAILABLE:-}" != "true" ]; then
  reason="macos-app: ${MACOS_APP_RESULT:-unknown}"
elif [ ! -f "$dist/Agnes-macOS.zip" ] || [ ! -f "$dist/Agnes-macOS.json" ]; then
  reason="macos-app: ${MACOS_APP_RESULT:-unknown}, artifact not downloaded"
else
  expected=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["sha256"])' "$dist/Agnes-macOS.json" 2>/dev/null || true)
  actual=$(sha256sum "$dist/Agnes-macOS.zip" | cut -d' ' -f1)
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    reason="macos-app: ${MACOS_APP_RESULT:-unknown}, zip does not match its metadata"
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
