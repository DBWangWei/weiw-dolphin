#!/bin/zsh
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
exec /usr/bin/python3 "$here/../reader.py" "$here/model-disagreement.json" \
  --data-dir "$HOME/Library/Application Support/WeiW Reader Standalone/Demo" \
  --port 45685 "$@"
