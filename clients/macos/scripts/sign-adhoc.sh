#!/bin/zsh
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
bundle_dir="${1:-}"
if [[ -z "$bundle_dir" || ! -d "$bundle_dir" ]]; then
  echo "usage: sign-adhoc.sh PATH/TO/Agnes.app" >&2
  exit 2
fi

macho_list="$(mktemp)"
trap 'rm -f "$macho_list"' EXIT
python3 -I "$script_dir/list_macho.py" "$bundle_dir" > "$macho_list"
while IFS= read -r -d '' macho; do
  codesign --force --sign - "$macho"
done < "$macho_list"
codesign --force --sign - "$bundle_dir"
codesign --verify --deep --strict "$bundle_dir"
