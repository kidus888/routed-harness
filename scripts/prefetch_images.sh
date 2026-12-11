#!/usr/bin/env bash
# Build each task's Docker image once, ahead of the graded runs, so Harbor's own build is a cache hit.
#
# On this machine's slow, unreliable connection a task's first build (its multi-GB base image) takes
# 10 minutes or more; afterwards Harbor's build of the same Dockerfile takes seconds (run 4,
# experiments/NOTES.md). This script pays that cost before the API runs start, retrying each task
# (Docker keeps finished layers between tries), and stops before the disk gets too full. Images
# already built are skipped, so it can be restarted at any time; while Docker Hub does not answer
# (Wi-Fi down) it waits instead of using up tries.
#
#   scripts/prefetch_images.sh <exported-dataset-dir> tasks/tuning.txt
#
# <exported-dataset-dir> is the folder `harbor datasets download <dataset> --export -o <dir>` made
# (one folder per task, each with environment/Dockerfile). Images are tagged prefetch/<task>:latest;
# remove them with: docker images --filter 'reference=prefetch/*' -q | xargs -r docker rmi
set -euo pipefail

dataset=${1:?usage: prefetch_images.sh <exported-dataset-dir> <task-list>}
list=${2:?usage: prefetch_images.sh <exported-dataset-dir> <task-list>}
min_free_gb=${MIN_FREE_GB:-15}
tries=${TRIES:-5}

free_gb() { df --output=avail -BG /var/lib/docker 2>/dev/null | tail -1 | tr -dc 0-9; }
online() { curl -s -o /dev/null --max-time 15 https://registry-1.docker.io/v2/; }
wait_online() {
  online && return 0
  echo "     $(date +%H:%M:%S) offline: Docker Hub does not answer; waiting" >&2
  until online; do sleep 60; done
  echo "     $(date +%H:%M:%S) back online" >&2
}

ok=0 failed=()
while read -r task; do
  [[ -z $task || $task == \#* ]] && continue
  env_dir="$dataset/$task/environment"
  if [[ ! -f $env_dir/Dockerfile ]]; then
    echo "skip $task: no $env_dir/Dockerfile" >&2; failed+=("$task"); continue
  fi
  if (( $(free_gb) < min_free_gb )); then
    echo "stopping: under ${min_free_gb} GB free on disk" >&2; break
  fi
  tag="prefetch/$(echo "$task" | tr '[:upper:]' '[:lower:]'):latest"
  if docker image inspect "$tag" >/dev/null 2>&1; then
    echo "have $task" >&2; ok=$((ok + 1)); continue
  fi
  for i in $(seq 1 "$tries"); do
    wait_online
    start=$(date +%s)
    if docker build -q -t "$tag" "$env_dir" >/dev/null; then
      echo "ok   $task ($(( $(date +%s) - start )) s, try $i, $(free_gb) GB free)" >&2; ok=$((ok + 1)); break
    fi
    echo "     $task: try $i failed" >&2
    (( i == tries )) && failed+=("$task")
    sleep 10
  done
done < "$list"

echo "built $ok; failed: ${failed[*]:-none}" >&2
[[ ${#failed[@]} -eq 0 ]]
