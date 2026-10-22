#!/usr/bin/env bash
set -euo pipefail

main_ref="${1:-origin/main}"
found=0
branch_cut() {
  [ -n "$(git log -1 --format='%(trailers:key=Release-Branch-Cut,valueonly)' "$1")" ]
}
while read -r tag; do
  if branch_cut "${tag}^{commit}"; then
    echo "$tag"
    found=1
  fi
done < <(git tag --no-merged "$main_ref" --list 'v*')
while read -r branch; do
  while read -r commit; do
    if branch_cut "$commit"; then
      echo "${branch#refs/remotes/origin/}"
      found=1
      break
    fi
  done < <(git rev-list "$main_ref..$branch")
done < <(git for-each-ref --no-merged "$main_ref" --format='%(refname)' 'refs/remotes/origin/release/')
exit "$found"
