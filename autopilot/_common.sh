#!/bin/bash
# Shared setup for the launchd wrappers: repo paths, PATH, Python, per-step time limits.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO" || exit 1
# launchd starts jobs with a bare PATH (no Homebrew, no nvm), so npx would not be found. install.sh saves
# the PATH it was run with into .autopilot-env.
[ -f "$REPO/.autopilot-env" ] && . "$REPO/.autopilot-env"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PY="$REPO/.venv/bin/python3"
[ -x "$PY" ] || PY="$(command -v python3)"
DATA="${AUTOPILOT_DATA:-$REPO/data}"
mkdir -p "$DATA"
LOG="$DATA/local-run.log"
# Hard time limit per step (macOS has no `timeout`): perl's alarm survives exec, and SIGALRM ends the process.
limit() { local secs=$1; shift; perl -e 'alarm shift; exec @ARGV or die "exec: $!"' "$secs" "$@"; }
notify() { command -v osascript >/dev/null && osascript -e "display notification \"$2\" with title \"$1\"" >/dev/null 2>&1 || true; }
# One run at a time per job. mkdir is atomic. A lock whose process is gone is taken over; a run still holding
# the lock after MAX_AGE seconds is stuck (each step has its own time limit), so it is ended and replaced.
take_lock() {
  LOCK="${TMPDIR:-/tmp}/autopilot-$1.lock"; local max_age=$2
  if ! mkdir "$LOCK" 2>/dev/null; then
    local old age
    old=$(cat "$LOCK/pid" 2>/dev/null)
    age=$(( $(date +%s) - $(stat -f %m "$LOCK" 2>/dev/null || stat -c %Y "$LOCK" 2>/dev/null || date +%s) ))
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null && [ "$age" -lt "$max_age" ]; then exit 0; fi
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
      pkill -TERM -P "$old" 2>/dev/null; sleep 2; kill -TERM "$old" 2>/dev/null; sleep 2
      echo "$(date '+%Y-%m-%d %H:%M') | $1: ended a stuck run (pid $old, lock held ${age}s)" >> "$LOG"
    fi
    rm -rf "$LOCK"; mkdir "$LOCK" || exit 0
  fi
  echo $$ > "$LOCK/pid"
  trap 'rm -rf "$LOCK"' EXIT
}
new_drafts_notice() {  # $1 = number of draft batches before the step
  shopt -s nullglob; local after=("$DATA"/COLD-local-*.json)
  if [ ${#after[@]} -gt "$1" ]; then
    local latest n; latest=$(ls -t "${after[@]}" | head -1)
    n=$("$PY" -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" "$latest")
    notify "Job hunt: new leads" "$n new draft(s) ready. Open http://127.0.0.1:8787"
  fi
}
count_drafts() { shopt -s nullglob; local a=("$DATA"/COLD-local-*.json); echo ${#a[@]}; }
