#!/usr/bin/env bash
# Run Pi 1.8.0 with the routed-harness plugin inside a Docker container (CONTAINER_ENGINE=podman
# uses rootless Podman instead).
#
# The container gets only:
#   - plugin/, policy/ and config/, read-only, under /opt/routed-harness/ (the plugin looks for
#     policy/ and config/ two folders above plugin/src/);
#   - one workspace at /work, which Pi may change (default: a new empty folder);
#   - one output folder at /out for Pi's sessions and the plugin's traces
#     (default: experiments/container/<UTC time>/);
#   - OPENROUTER_API_KEY and NVIDIA_API_KEY (and ANTHROPIC_API_KEY / OPENAI_API_KEY if present),
#     read from .env without printing them;
#   - any ROUTER_MODE, ROUTER_ENGINE, ROUTER_CHILD or ROUTER_RUN_META set in your shell.
# It never sees the repository root, .env itself, your home folder or DAYTONA_API_KEY.
#
# Usage: scripts/pi-container.sh [--work DIR] [--out DIR] [-- PI ARGUMENTS...]
#   scripts/pi-container.sh                         # interactive Pi in an empty workspace
#   scripts/pi-container.sh -- -p "Say hi"          # one prompt, then exit
#   ROUTER_MODE=auto scripts/pi-container.sh --work ~/scratch/repo -- \
#       --provider openrouter --model anthropic/claude-sonnet-5.5
# Needs Docker (see README) and plugin/node_modules (run `npm ci` in plugin/ once).
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
engine=${CONTAINER_ENGINE:-docker}
image=routed-harness-pi:1.8.0
work=""
out="$repo/experiments/container/$(date -u +%Y%m%dT%H%M%SZ)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --work) work=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done

[[ -f $repo/.env ]] || { echo "no .env in $repo" >&2; exit 1; }
[[ -d $repo/plugin/node_modules ]] || { echo "run 'npm ci' in plugin/ first" >&2; exit 1; }
command -v "$engine" >/dev/null || { echo "$engine is not installed (see README)" >&2; exit 1; }
"$engine" info >/dev/null 2>&1 || {
  echo "cannot reach $engine: is the service running, and are you in the docker group? (see README)" >&2; exit 1; }

if [[ -z $work ]]; then
  work=$(mktemp -d)
  echo "workspace: $work (new, empty)" >&2
fi
work=$(realpath "$work")

# Refuse a workspace that is, or contains, the filesystem root, your home folder or this repository,
# or that holds a .env file: Pi can read everything under /work.
if [[ $work == / || -e $work/.env ]]; then
  echo "refusing workspace $work" >&2; exit 1
fi
for guarded in "$HOME" "$repo"; do
  if [[ "$guarded/" == "$work"/* ]]; then
    echo "refusing workspace $work: it contains $guarded" >&2; exit 1
  fi
done

mkdir -p "$out"
out=$(realpath "$out")
echo "output:    $out" >&2

if ! "$engine" image inspect "$image" >/dev/null 2>&1; then
  "$engine" build -t "$image" -f "$repo/container/Containerfile" "$repo/container"
fi

# The provider keys, rewritten from `KEY = "value"` to the KEY=value form --env-file reads.
# The output goes straight to the container engine through a pipe and is never shown.
provider_keys() {
  sed -nE "s/^[[:space:]]*(export[[:space:]]+)?(OPENROUTER_API_KEY|NVIDIA_API_KEY|ANTHROPIC_API_KEY|OPENAI_API_KEY)[[:space:]]*=[[:space:]]*[\"']?([^\"']*)[\"']?[[:space:]]*\$/\2=\3/p" \
    "$repo/.env"
}

if [[ $engine == podman ]]; then
  user=(--userns=keep-id)            # files Pi writes in /work and /out stay yours
else
  user=(--user "$(id -u):$(id -g)")  # Docker: run as you, not as root
fi
tty=()
[[ -t 0 && -t 1 ]] && tty=(-it)
pass=()
for v in ROUTER_MODE ROUTER_ENGINE ROUTER_CHILD ROUTER_RUN_META ROUTER_SUBTASK_TIMEOUT_S; do
  [[ -n ${!v:-} ]] && pass+=(-e "$v")
done

"$engine" run --rm "${tty[@]}" "${user[@]}" \
  --cap-drop=ALL --security-opt=no-new-privileges --pids-limit=1024 --memory=4g \
  --env-file <(provider_keys) \
  "${pass[@]}" \
  -e ROUTER_TRACE_DIR=/out/traces \
  -v "$repo/plugin:/opt/routed-harness/plugin:ro" \
  -v "$repo/policy:/opt/routed-harness/policy:ro" \
  -v "$repo/config:/opt/routed-harness/config:ro" \
  -v "$work:/work" \
  -v "$out:/out" \
  "$image" --session-dir /out/sessions -e /opt/routed-harness/plugin/src/index.ts "$@"
