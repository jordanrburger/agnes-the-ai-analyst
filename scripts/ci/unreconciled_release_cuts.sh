#!/usr/bin/env bash
set -euo pipefail

main_ref="${1:-origin/main}"
found=0
version_at() {
  git show "$1:pyproject.toml" 2>/dev/null | awk -F'"' '/^version = /{print $2; exit}'
}
cut_on_main() {
  local commit parent
  commit="$(git rev-parse "${1}^{commit}")"
  parent="$(git rev-parse -q --verify "${commit}^" || true)"
  [ -n "$parent" ] && git merge-base --is-ancestor "$parent" "$main_ref" \
    && [ "$(version_at "$commit")" != "$(version_at "$parent")" ]
}
while read -r tag; do
  [[ "$tag" =~ ^v[1-9][0-9]{3}\.([1-9]|[1-4][0-9]|5[0-3])\.(0|[1-9][0-9]*)$ ]] || continue
  if cut_on_main "$tag"; then
    echo "$tag"
    found=1
  fi
done < <(git tag --no-merged "$main_ref" --list 'v*')
while read -r branch; do
  [[ "${branch#refs/remotes/origin/}" =~ ^release/[1-9][0-9]{3}\.([1-9]|[1-4][0-9]|5[0-3])$ ]] || continue
  while read -r commit; do
    if cut_on_main "$commit"; then
      echo "${branch#refs/remotes/origin/}"
      found=1
      break
    fi
  done < <(git rev-list "$main_ref..$branch")
done < <(git for-each-ref --no-merged "$main_ref" --format='%(refname)' 'refs/remotes/origin/release/')
exit "$found"
