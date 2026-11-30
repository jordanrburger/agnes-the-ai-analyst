#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
admin_call "${1:?usage: admin_api.sh <host> <method> <path> [json-body]}" "${2:?method}" "${3:?path}" "${4:-}"
