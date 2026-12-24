#!/bin/sh
# Starts Rosa Tikitoko on macOS and Linux. The first run also installs uv, which brings its own Python.
cd "$(dirname "$0")" || exit 1
PATH="$HOME/.local/bin:$PATH"
export PATH
if ! command -v uv >/dev/null 2>&1; then
  echo "Kurulum aracı uv iniyor."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  if ! command -v uv >/dev/null 2>&1; then
    echo "uv kurulamadı. İnternetini kontrol edip tekrar dene ya da şuradan kur: https://docs.astral.sh/uv/"
    exit 1
  fi
fi
exec uv run --quiet --no-project --isolated --python 3.13 tools/start.py "$@"
