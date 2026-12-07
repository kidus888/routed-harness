#!/usr/bin/env bash
# Run Pi + the routing plugin against the fake provider on a tiny buggy repo.
# Usage: experiments/fake/run.sh [out_dir]   (ROUTER_MODE=off to compare)
# No API keys are used; Pi runs with an isolated config dir.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../.." && pwd)
OUT=${1:-$(mktemp -d)}; mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
PORT=${FAKE_PORT:-8787}
WS="$OUT/workspace"; rm -rf "$WS"; mkdir -p "$WS"
cat > "$WS/calc.py" <<'PY'
def add(a, b):
    return a - b
PY
cat > "$WS/test_calc.py" <<'PY'
import unittest
from calc import add

class TestAdd(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

if __name__ == "__main__":
    unittest.main()
PY
rm -f "$OUT/provider.jsonl"
FAKE_LOG="$OUT/provider.jsonl" node "$HERE/server.mjs" "$PORT" "${FAKE_SCENARIO:-fix-bug}" &
SERVER=$!; trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 0.5
cd "$WS"
env -i HOME="$HOME" PATH="$PATH" TERM=dumb \
  PI_CODING_AGENT_DIR="$OUT/agent" FAKE_PORT="$PORT" \
  ROUTER_MODE="${ROUTER_MODE:-auto}" ROUTER_ENGINE="${ROUTER_ENGINE:-rules}" \
  ROUTER_POOL="$HERE/pool.json" ROUTER_PRICES="$HERE/prices.json" \
  ROUTER_TRACE_DIR="$OUT/trace" ROUTER_RUN_META='{"config":"fake","taskId":"fix-bug","attempt":1}' \
  pi -p "Fix the bug in calc.py so the tests pass." \
     -e "$HERE/fake-providers.ts" -e "$REPO/plugin/src/index.ts" \
     --provider fake-anthropic --model big --session-dir "$OUT/sessions" 2>&1 | tee "$OUT/pi.txt"
echo "--- out: $OUT"
