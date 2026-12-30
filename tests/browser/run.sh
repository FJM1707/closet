#!/usr/bin/env bash
# Headless Firefox test of the body-points page and the dress-up board.
# Needs firefox + selenium (requirements-dev.txt). Uses a throwaway data dir.
set -euo pipefail
cd "$(dirname "$0")/../.."
TMP=$(mktemp -d)
trap 'kill $SERVER 2>/dev/null || true; rm -rf "$TMP"' EXIT
.venv/bin/python tests/browser/seed.py "$TMP"
CLOSET_INSTANCE=$TMP/inst CLOSET_DATA=$TMP/data .venv/bin/gunicorn -w 1 --threads 4 \
  -b 127.0.0.1:8765 "closet:create_app()" > "$TMP/server.log" 2>&1 &
SERVER=$!
sleep 2
.venv/bin/python tests/browser/board_e2e.py http://127.0.0.1:8765 "$TMP"
