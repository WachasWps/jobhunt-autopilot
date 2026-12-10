#!/bin/bash
# launchd job: public job boards (HN "Who is hiring", Himalayas, We Work Remotely), no browser. Drafts leads,
# emails them only if Auto-send is on, then re-checks Gmail for replies to everything you sent.
set -uo pipefail
. "$(dirname "$0")/_common.sh"
take_lock local 7200

before=$(count_drafts)
limit 2400 "$PY" autopilot/draft_local.py --limit 25 >> "$LOG" 2>&1
new_drafts_notice "$before"
# Application tracker: match every application against Gmail (replies, rejections, next steps, bounces).
[ -f "$HOME/.gmail-app-pass" ] || [ -n "${GMAIL_APP_PASSWORD:-}" ] && limit 900 "$PY" autopilot/app_tracker.py >> "$LOG" 2>&1
# Health check: the browser job logs one "linkedin_jobs:" line per run. If it is switched on and none has landed in
# 4 hours, that job is stuck or Chrome is unreachable, so say so instead of failing silently. At most once every 4 hours.
last=$(grep -E '^[0-9-]+ [0-9:]+ \| linkedin_jobs:' "$LOG" 2>/dev/null | tail -1 | cut -c1-16)
if [ -n "$last" ] && launchctl list com.jobhunt-autopilot.social >/dev/null 2>&1; then
  age=$(( $(date +%s) - $(date -j -f '%Y-%m-%d %H:%M' "$last" +%s 2>/dev/null || date +%s) ))
  WARNED="${TMPDIR:-/tmp}/autopilot-social-warned"
  if [ "$age" -gt 14400 ] && { [ ! -f "$WARNED" ] || [ $(( $(date +%s) - $(stat -f %m "$WARNED") )) -gt 14400 ]; }; then
    touch "$WARNED"
    notify "Job hunt: automation stalled" "No LinkedIn run since $last. Is Chrome open? Check http://127.0.0.1:8787"
  fi
fi
