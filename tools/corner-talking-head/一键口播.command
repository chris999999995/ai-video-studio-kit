#!/bin/bash
set -eu
umask 077
export PATH="${VIRTUAL_ENV:-$HOME/.venv}/bin:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
exec "${STUDIO_PYTHON:-${VIRTUAL_ENV:-$HOME/.venv}/bin/python}" -B "$(dirname "$0")/studio.py" "$@"
