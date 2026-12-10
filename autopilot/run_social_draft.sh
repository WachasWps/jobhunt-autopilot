#!/bin/bash
# launchd job: LinkedIn / X / Reddit through your real Chrome. Drafts leads (emails them only if Auto-send is on),
# then LinkedIn Easy Apply, then LinkedIn/X DMs. Every step is off until you switch it on in the dashboard.
set -uo pipefail
. "$(dirname "$0")/_common.sh"
take_lock social 10800

before=$(count_drafts)
limit 3000 "$PY" autopilot/draft_social.py --limit 25 >> "$LOG" 2>&1
new_drafts_notice "$before"
# Easy Apply in the same Chrome session, after the cold-email pass (same lock, so the two never drive Chrome at
# once). Stops itself on LinkedIn's daily Easy Apply limit, the dashboard's daily cap, and any captcha or checkpoint.
limit 3600 "$PY" autopilot/easy_apply.py --max 25 >> "$LOG" 2>&1
# LinkedIn connection notes to job posters (including every job Easy Apply just applied to), one follow-up after
# they accept, and X DMs. Capped per day; stops on LinkedIn's invitation limit or any checkpoint.
limit 1500 "$PY" autopilot/dm_outreach.py --max 10 >> "$LOG" 2>&1
