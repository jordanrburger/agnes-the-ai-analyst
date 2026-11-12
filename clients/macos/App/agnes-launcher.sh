#!/bin/sh
set -eu

here="${0%/*}"

case "$(/usr/bin/uname -m)" in
  arm64)
    tree="$here/../arm64"
    missing="agnes: this copy of the Agnes app is for Intel Macs. Download the Apple Silicon version from your Agnes instance."
    ;;
  x86_64)
    tree="$here/../x86_64"
    missing="agnes: this copy of the Agnes app is for Apple Silicon Macs. Open the app without Rosetta, or on an Intel Mac download the Intel version from your Agnes instance."
    ;;
  *)
    echo "agnes: this Mac's processor is not supported by the bundled Agnes CLI" >&2
    exit 1
    ;;
esac

if [ ! -x "$tree/bin/python3" ]; then
  echo "$missing" >&2
  exit 1
fi

exec "$tree/bin/python3" -I -B -c 'import sys; sys.argv = sys.argv[1:]; from cli.main import main; main()' "$0" "$@"
