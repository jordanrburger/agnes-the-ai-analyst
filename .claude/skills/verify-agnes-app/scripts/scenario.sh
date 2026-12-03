#!/usr/bin/env bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
PORT="$("$SCRIPTS/port.sh")"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
FILE="$RUN_DIR/scenario.json"
LIBRARY="$(cd "$SCRIPTS/.." && pwd)/scenarios"

usage() {
  cat >&2 <<'USAGE'
usage: scenario.sh list                 named scenarios in the repository
       scenario.sh show                 what is active on this checkout's instance
       scenario.sh use <name>           answer the named scenario's requests as it says
       scenario.sh clear                real answers again; "simulated" notes stay
       scenario.sh simulated "<text>"   add a note to the Simulated mark on every page
       scenario.sh reset                no scenario and no notes
USAGE
  exit 2
}

[[ $# -ge 1 ]] || usage
[[ "$1" == list ]] || {
  [[ -d "$RUN_DIR" ]] || { echo "scenario: no run dir $RUN_DIR; start the instance with launch.sh first" >&2; exit 1; }
  [[ "$("$SCRIPTS/owner.sh" "$RUN_DIR")" == "$ROOT" ]] || { echo "scenario: $RUN_DIR was not launched from $ROOT; nothing changed" >&2; exit 1; }
}

edit() {
  python3 - "$FILE" "$@" <<'PY'
import json
import os
import sys

target, action, *rest = sys.argv[1:]
try:
    with open(target, encoding="utf-8") as handle:
        current = json.load(handle)
except (OSError, ValueError):
    current = {}
if not isinstance(current, dict):
    current = {}
notes = [n for n in current.get("simulated", []) if isinstance(n, str)]
if action == "use":
    with open(rest[0], encoding="utf-8") as handle:
        chosen = json.load(handle)
    result = {
        "name": chosen.get("name", ""),
        "description": chosen.get("description", ""),
        "rules": chosen.get("rules", []),
        "simulated": notes,
    }
elif action == "clear":
    result = {"name": "", "rules": [], "simulated": notes}
else:
    result = dict(current)
    result.setdefault("name", "")
    result.setdefault("rules", [])
    result["simulated"] = notes + [rest[0]]
partial = f"{target}.{os.getpid()}.tmp"
with open(partial, "w", encoding="utf-8") as handle:
    json.dump(result, handle, indent=1)
os.replace(partial, target)
PY
}

case "$1" in
  list)
    python3 - "$LIBRARY" <<'PY'
import json
import sys
from pathlib import Path

for file in sorted(Path(sys.argv[1]).glob("*.json")):
    scenario = json.loads(file.read_text(encoding="utf-8"))
    print(f"{scenario.get('name', file.stem):32} {scenario.get('description', '')}")
PY
    ;;
  show)
    if [[ -f "$FILE" ]]; then cat "$FILE"; echo; else echo "scenario: none active"; fi
    ;;
  use)
    [[ $# -eq 2 ]] || usage
    [[ "$2" =~ ^[a-z0-9-]+$ ]] || { echo "scenario: a scenario name is lowercase letters, digits and dashes; scenario.sh list shows the names" >&2; exit 1; }
    SOURCE="$LIBRARY/$2.json"
    [[ -f "$SOURCE" ]] || { echo "scenario: no scenario named '$2'; scenario.sh list shows the names" >&2; exit 1; }
    edit use "$SOURCE"
    echo "scenario: $2 is active on http://127.0.0.1:$PORT (reload the page)"
    ;;
  clear)
    edit clear
    echo "scenario: cleared on http://127.0.0.1:$PORT"
    ;;
  simulated)
    [[ $# -eq 2 && -n "$2" ]] || usage
    edit note "$2"
    echo "scenario: every page now carries the mark 'Simulated: … $2'"
    ;;
  reset)
    rm -f "$FILE"
    echo "scenario: reset on http://127.0.0.1:$PORT"
    ;;
  *) usage ;;
esac
