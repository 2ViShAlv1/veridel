#!/usr/bin/env bash
# Headless-Chrome screenshots of dashboard pages for docs/screenshots/.  Usage: scripts/screenshots.sh name=/path ...
set -eu
mkdir -p docs/screenshots
for pair in "$@"; do
  name=${pair%%=*}; path=${pair#*=}
  google-chrome --headless=new --disable-gpu --no-sandbox --hide-scrollbars --window-size=1300,${H:-1600} \
    --screenshot="$PWD/docs/screenshots/$name.png" "http://localhost:8000$path" >/dev/null 2>&1
  echo "docs/screenshots/$name.png"
done
