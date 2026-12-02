#!/usr/bin/env bash
set -euo pipefail

version="${1:?usage: release_branch_absent.sh YYYY.W.P [remote]}"
remote="${2:-origin}"
[[ "$version" =~ ^([1-9][0-9]{3}\.([1-9]|[1-4][0-9]|5[0-3]))\.(0|[1-9][0-9]*)$ ]] || { echo "$version is not YYYY.W.P" >&2; exit 1; }
ref="refs/heads/release/${BASH_REMATCH[1]}"
if ! heads="$(git ls-remote --heads "$remote" "$ref")"; then
  echo "could not read whether ${ref#refs/heads/} exists on $remote" >&2
  exit 1
fi
while IFS=$'\t' read -r _ name; do
  if [ "$name" = "$ref" ]; then
    echo "${ref#refs/heads/} exists already, so a later version of its week is a patch on that branch (release_cut.py --patch), never a cut from main. To run more of main on one instance before the next week's release, pin a main build instead: docs/RELEASING.md § A later version of a week" >&2
    exit 1
  fi
done <<< "$heads"
