#!/usr/bin/env bash
# Prepare Node 22, Pi and the plugin's runtime dependencies once, for local Docker task runs.
#
# Harbor's Pi adapter downloads nvm, Node 22 and Pi inside every task container. On a slow or
# unreliable connection that fails (2026-12-10: over 6 minutes, then a reset connection to GitHub).
# This script downloads them once into a folder, which run_config.py --env docker mounts read-only
# at /opt/pi-runtime in each task container; harbor_ext/routed_pi.py then uses it instead.
#
#   scripts/prepare_pi_runtime.sh          # safe to re-run: a finished download is not repeated
#
# Folder: $PI_RUNTIME_DIR (default ~/.cache/routed-harness/pi-runtime). Node is the newest 22.x
# (what Harbor's "nvm install 22" picks), checked against nodejs.org's SHA-256 list. npm runs inside
# a container with --ignore-scripts, as Harbor's adapter does; Pi itself is only started there for
# `pi --version`. Re-run after changing plugin/package-lock.json or the Pi version.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
dest=${PI_RUNTIME_DIR:-$HOME/.cache/routed-harness/pi-runtime}
pi_version=1.8.0
mount=/opt/pi-runtime          # harbor_ext/routed_pi.py: PI_RUNTIME_MOUNT
image=docker.io/library/node:24-slim
retry=(--retry 20 --retry-all-errors --retry-delay 5 --connect-timeout 30)

mkdir -p "$dest/downloads"
dest=$(realpath "$dest")
rm -f "$dest/READY"            # a half-finished folder is never used

echo "1/3 Node 22: finding the newest release" >&2
curl -fsSL "${retry[@]}" -o "$dest/downloads/SHASUMS256.txt" https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt
line=$(grep -E '  node-v22\.[0-9]+\.[0-9]+-linux-x64\.tar\.xz$' "$dest/downloads/SHASUMS256.txt")
sha=${line%% *}
file=${line##* }
node_version=${file#node-}
node_version=${node_version%-linux-x64.tar.xz}
tarball="$dest/downloads/$file"

checksum_ok() { echo "$sha  $tarball" | sha256sum -c --quiet >/dev/null 2>&1; }
if ! checksum_ok; then
  echo "    downloading $file (resumes where a previous try stopped)" >&2
  curl -fL "${retry[@]}" -C - -o "$tarball" "https://nodejs.org/dist/$node_version/$file" || true
  if ! checksum_ok; then
    rm -f "$tarball"
    echo "Node download incomplete or corrupt; run this script again" >&2
    exit 1
  fi
fi
rm -rf "$dest/node"
mkdir -p "$dest/node"
tar -xJf "$tarball" -C "$dest/node" --strip-components=1
echo "    Node $node_version ready" >&2

echo "2/3 Pi $pi_version and the plugin's dependencies (in a container)" >&2
mkdir -p "$dest/plugin"
cp "$repo/plugin/package.json" "$repo/plugin/package-lock.json" "$dest/plugin/"
rm -rf "$dest/plugin/node_modules"
docker run --rm --user "$(id -u):$(id -g)" --cap-drop=ALL --security-opt=no-new-privileges \
  -e HOME=/tmp/home -e npm_config_cache=/tmp/npm-cache \
  -e npm_config_fetch_retries=10 -e npm_config_fetch_retry_maxtimeout=120000 -e npm_config_fetch_timeout=600000 \
  -v "$dest:$mount" --entrypoint bash "$image" -c "
    set -euo pipefail
    export PATH=$mount/node/bin:\$PATH
    npm install -g --ignore-scripts --no-audit --no-fund @earendil-works/pi-coding-agent@$pi_version
    [ \"\$(pi --version | tail -1)\" = $pi_version ]
    cd $mount/plugin && npm ci --omit=dev --ignore-scripts --no-audit --no-fund
    sha256sum package-lock.json | cut -d' ' -f1 > package-lock.sha256
  "

echo "3/3 finishing" >&2
cat > "$dest/nvm.sh" <<EOF
# Stand-in for nvm, written by scripts/prepare_pi_runtime.sh. Harbor's Pi adapter runs
# ". ~/.nvm/nvm.sh" before Pi; this puts the prepared Node $node_version and Pi $pi_version on PATH.
export PATH="$mount/node/bin:\$PATH"
EOF
printf 'node=%s\npi=%s\n' "$node_version" "$pi_version" > "$dest/READY"
echo "ready: $dest (Node $node_version, Pi $pi_version, $(du -sh "$dest" | cut -f1))" >&2
