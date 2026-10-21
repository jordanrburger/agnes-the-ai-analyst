#!/usr/bin/env bash
set -euo pipefail

main_ref="${1:-origin/main}"
found=0
while read -r tag; do
  [[ "$tag" =~ ^v[1-9][0-9]{3}\.([1-9]|[1-4][0-9]|5[0-3])\.(0|[1-9][0-9]*)$ ]] || continue
  commit="$(git rev-parse "${tag}^{commit}")"
  parent="$(git rev-parse -q --verify "${commit}^" || true)"
  if [ -n "$parent" ] && git merge-base --is-ancestor "$parent" "$main_ref"; then
    echo "$tag"
    found=1
  fi
done < <(git tag --no-merged "$main_ref" --list 'v*')
exit "$found"
