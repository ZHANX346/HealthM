#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
exec "$PWD/.bridge/venv/bin/python" "$PWD/healthm_connect.py"
