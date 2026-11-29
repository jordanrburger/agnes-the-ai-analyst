#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
check_host "${1:?usage: check_host.sh <host>}"
