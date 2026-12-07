#!/usr/bin/env bash
# One command: install the pinned Pi and the routing plugin for the current user.
# Run it inside a container or sandbox, never next to personal credentials
# (Pi has no permission prompts and extensions run with full access).
#   scripts/install_plugin.sh            # Pi 1.8.0 + plugin into ~/.pi/agent/extensions/routed-harness
# Then: pi --model routed/auto   (or set ROUTER_MODE=off for a pinned run; /route off at any time)
set -euo pipefail
PI_VERSION=1.8.0
REPO=$(cd "$(dirname "$0")/.." && pwd)
DEST="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/extensions/routed-harness"
npm install -g --ignore-scripts "@earendil-works/pi-coding-agent@${PI_VERSION}"
rm -rf "$DEST"; mkdir -p "$DEST/plugin"
cp -r "$REPO/plugin/src" "$REPO/plugin/package.json" "$REPO/plugin/package-lock.json" "$DEST/plugin/"
cp -r "$REPO/policy" "$REPO/config" "$DEST/"
# Discovery reads <dir>/package.json with a pi.extensions field; point it at the plugin entry.
cat > "$DEST/package.json" <<JSON
{ "name": "routed-harness-install", "private": true, "pi": { "extensions": ["plugin/src/index.ts"] } }
JSON
(cd "$DEST/plugin" && npm ci --omit=dev --ignore-scripts --no-audit --no-fund)
echo "Installed: Pi $(pi --version) + routed-harness in $DEST"
