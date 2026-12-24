#!/bin/zsh
set -eu
exec /usr/bin/python3 "$(dirname "$0")/reader.py" "$@"
