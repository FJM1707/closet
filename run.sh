#!/usr/bin/env bash
# Start Closet (web + background-removal worker), bound only to the LAN IPv4.
set -euo pipefail
cd "$(dirname "$0")"

IFACE="${CLOSET_IFACE:-wlo1}"
PORT="${CLOSET_PORT:-8000}"
IP=$(ip -4 -o addr show dev "$IFACE" scope global | awk '{print $4}' | cut -d/ -f1 | head -n1)

if [[ -z "$IP" ]]; then
  echo "No IPv4 address on $IFACE. Set CLOSET_IFACE to your LAN interface." >&2
  exit 1
fi
if [[ ! -f "${CLOSET_INSTANCE:-instance}/secrets.json" ]]; then
  echo "No password set. Run: .venv/bin/python scripts/set_password.py" >&2
  exit 1
fi

# Large uploads spool to disk here instead of /tmp (tmpfs, i.e. RAM, on Debian 13).
export TMPDIR="${CLOSET_DATA:-$PWD/data}/tmp"
mkdir -p "$TMPDIR"

.venv/bin/python -m closet.worker &
WORKER=$!
trap 'kill $WORKER 2>/dev/null; wait $WORKER 2>/dev/null' EXIT

echo "Closet: http://$(hostname).local:$PORT  (listening on $IP:$PORT only)"
.venv/bin/gunicorn --workers 1 --threads 4 --timeout 300 --bind "$IP:$PORT" \
  --access-logfile - "closet:create_app()"
