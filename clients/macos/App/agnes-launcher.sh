#!/bin/sh
set -eu

here="${0%/*}"

case "$(/usr/bin/uname -m)" in
  arm64) tree="$here/../arm64" ;;
  x86_64) tree="$here/../x86_64" ;;
  *)
    echo "agnes: this Mac's processor is not supported by the bundled Agnes CLI" >&2
    exit 1
    ;;
esac

exec "$tree/bin/python3" -I -B -c 'import sys; sys.argv = sys.argv[1:]; from cli.main import main; main()' "$0" "$@"
