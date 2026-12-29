#!/bin/sh
# Finds a Python and runs install.py with it. Options: ./install.sh --help
set -eu
here=$(cd "$(dirname "$0")" && pwd)

for python in python3 python \
    /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
        exec "$python" "$here/install.py" "$@"
    fi
done

echo "Python 3.9 or later is needed to run the installer." >&2
exit 1
