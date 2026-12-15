#!/usr/bin/env bash
# Start the stack on free host ports (Linux / macOS / WSL / Git Bash).
#   ./start.sh            pick free ports, write them to .env, docker compose up -d --build
#   ./start.sh --no-build without rebuilding the image
# Preferred ports: API 47800, UI 47801, MongoDB 47817 (or the values already in .env).
set -euo pipefail
cd "$(dirname "$0")"
ENV_FILE=.env
[ -f "$ENV_FILE" ] || { [ -f .env.example ] && cp .env.example "$ENV_FILE" || touch "$ENV_FILE"; }

get_env() { grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '\r' || true; }
set_env() {
  if grep -qE "^$1=" "$ENV_FILE"; then
    sed -i.bak -E "s|^$1=.*|$1=$2|" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
  else
    printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE"
  fi
}
port_free() {  # true if nothing listens on 127.0.0.1:port (loopback only)
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && return 1
  if command -v python3 >/dev/null 2>&1; then
    python3 -c "import socket,sys; s=socket.socket()
try: s.bind(('127.0.0.1', int(sys.argv[1])))
except OSError: sys.exit(1)" "$1"
  fi
}
TAKEN=" 47800 47801 47817 "   # preferred ports of the other services are not used as fallback
free_port() {  # first free port from $1 upwards
  local p=$1
  for _ in $(seq 1 200); do
    if [ "$p" = "$1" ] || [[ "$TAKEN" != *" $p "* ]]; then port_free "$p" && { echo "$p"; return; }; fi
    p=$((p + 1))
  done
  echo "no free port found from $1" >&2; exit 1
}

if [ -n "$(docker compose ps -q --status running api 2>/dev/null)" ]; then
  echo "stack is already running, keeping its ports"
else
  for spec in API_PORT:47800 UI_PORT:47801 MONGO_PORT:47817; do
    key=${spec%%:*}; def=${spec##*:}
    want=$(get_env "$key"); want=${want:-$def}
    got=$(free_port "$want")
    TAKEN="$TAKEN$got "
    [ "$got" != "$want" ] && echo "port $want is in use, using $got for $key"
    set_env "$key" "$got"
  done
fi

if [ "${1:-}" = "--no-build" ]; then docker compose up -d; else docker compose up -d --build; fi
echo
echo "Web UI:   http://localhost:$(get_env UI_PORT)"
echo "REST API: http://localhost:$(get_env API_PORT)/docs"
echo "MongoDB:  mongodb://localhost:$(get_env MONGO_PORT)"
