#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
KEY=${1:?usage: set_feature.sh <switch-key> <true|false|unset>}
VALUE=${2:?true, false or unset}
case "$VALUE" in true|false|unset) ;; *) echo "value must be true, false or unset" >&2; exit 1 ;; esac
docker exec -e KEY="$KEY" -e VALUE="$VALUE" "$(service_container api1)" python -c '
import os, yaml
from app.instance_overlay import overlay_write_lock, overlay_path, load_raw_overlay, write_overlay_sections, replace_overlay_file
key, value = os.environ["KEY"], os.environ["VALUE"]
with overlay_write_lock:
    if value == "unset":
        raw = yaml.safe_load(overlay_path().read_text()) or {}
        (raw.get("features") or {}).pop(key, None)
        replace_overlay_file(overlay_path(), yaml.dump(raw, default_flow_style=False, sort_keys=False))
    else:
        write_overlay_sections(overlay_path(), {"features": {key: value == "true"}})
print("features", load_raw_overlay().get("features"))
'
