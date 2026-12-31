#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077
if ! .venv/bin/python -c 'import PIL, numpy' >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    uv sync --frozen --no-install-project
  else
    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
  fi
fi
exec .venv/bin/python bench.py web "$@"
