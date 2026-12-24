#!/bin/zsh
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
exec /usr/bin/python3 "$here/../reader.py" --demo "$@"
