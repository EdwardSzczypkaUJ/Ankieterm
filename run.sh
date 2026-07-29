#!/usr/bin/env sh
set -eu
cd -- "$(dirname -- "$0")"
exec "${PYTHON_BIN:-python3}" -X utf8 streamlit_sac.py "$@"
