#!/usr/bin/env bash
# Watch a codex agent during an implementing run. Exits with one line when it
# compacts, commits, stops, becomes unreachable, or its uncommitted source diff grows past a threshold.
# Usage: watch-codex.sh <worker-address> <worktree> [max-diff-lines (default 1500)]
ADDRESS=${1:?worker address from comm}
WT=${2:?worktree path}
MAX=${3:-1500}
COMM=$(cd "$(dirname "$0")/../../communication/scripts" && pwd)/comm.py
ctx_of() { printf '%s\n' "$observation" | grep -o '"context":[0-9][0-9]*' | cut -d: -f2; }
PATHS=; for d in src scripts internal; do [ -d "$WT/$d" ] && PATHS="$PATHS $d"; done; PATHS=${PATHS:-.}
diff_lines() { git -C "$WT" diff --numstat -- $PATHS | awk '{s+=$1+$2} END {print s+0}'; }
observe() { if observation=$(python3 "$COMM" inspect --to "$ADDRESS" 2>/dev/null); then lost=0; else observation=; lost=$((lost + 1)); fi; }
lost=0; observe
prev_ctx=$(ctx_of)
prev_head=$(git -C "$WT" rev-parse HEAD)
while true; do
  sleep 20
  observe
  if [ "$lost" -ge 3 ]; then echo "LOST: worker unreachable for 3 checks at $(date +%H:%M)"; exit 0; fi
  ctx=$(ctx_of)
  head=$(git -C "$WT" rev-parse HEAD)
  status=$(printf '%s\n' "$observation" | grep -o '"status":"[a-z]*"' | head -1 | cut -d'"' -f4)
  lines=$(diff_lines)
  if [ -n "$ctx" ] && [ -n "$prev_ctx" ] && [ "$ctx" -gt $((prev_ctx + 15)) ]; then
    echo "COMPACTED: context ${prev_ctx}% -> ${ctx}% at $(date +%H:%M)"; exit 0
  fi
  # A rebase moves HEAD many times; only a finished rebase or a real commit counts.
  rebasing=
  for d in rebase-merge rebase-apply; do
    [ -d "$(git -C "$WT" rev-parse --git-path "$d")" ] && rebasing=1
  done
  if [ -n "$rebasing" ]; then prev_head=$head; fi
  if [ -z "$rebasing" ] && [ "$head" != "$prev_head" ]; then
    echo "COMMIT: $(git -C "$WT" log --oneline -1) at $(date +%H:%M)"; exit 0
  fi
  # Status flickers between turns; report a stop only when it holds for two checks in a row.
  if [ "$status" = "idle" ] || [ "$status" = "done" ] || [ "$status" = "blocked" ]; then
    if [ -n "$stopped_once" ]; then
      echo "STOPPED: status=$status context=${ctx}% at $(date +%H:%M)"; exit 0
    fi
    stopped_once=1
  else
    stopped_once=
  fi
  if [ "$lines" -gt "$MAX" ]; then
    echo "GROWTH: uncommitted source diff ${lines} lines > ${MAX} at $(date +%H:%M)"; exit 0
  fi
  [ -n "$ctx" ] && prev_ctx=$ctx
done
