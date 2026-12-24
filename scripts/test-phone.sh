#!/bin/bash
# Runs the phone app against a real server: the app's own code in Android's simulated
# environment, an SSH server set up by allow-phone.sh, and this backend with a scripted model.
# All of it on ports of its own, with a database of its own.
#
#   scripts/test-phone.sh                            what needs the server
#   scripts/test-phone.sh --tests "'*'"              every test of the app
set -euo pipefail
cd "$(dirname "$0")/.."
port=${PHONE_TEST_PORT:-8190}
if curl -s -o /dev/null "http://127.0.0.1:$port/"; then
  echo "Something already answers on port $port. Set PHONE_TEST_PORT to another one." >&2
  exit 1
fi
log=$(mktemp)
(cd backend && exec uv run python -m tests.phone_server "$port") > "$log" 2>&1 &
server=$!
trap 'kill $server 2>/dev/null || true; wait $server 2>/dev/null || true; rm -f "$log"' EXIT
tries=60
until curl -sf -o /dev/null "http://127.0.0.1:$port/api/health"; do
  kill -0 $server 2>/dev/null && [ $((tries--)) -gt 0 ] || { cat "$log"; exit 1; }
  sleep 0.5
done
status=0
NETWORK=host AGENT_SERVER="$port" android/build.sh testDebugUnitTest "${@:---tests '*WholeApp*'}" || status=$?
[ $status = 0 ] || tail -40 "$log"
exit $status
