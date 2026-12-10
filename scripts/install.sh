#!/bin/bash
# One-time setup: Python venv, your profile, and the three launchd jobs (macOS). Safe to run again.
#   bash scripts/install.sh            # set up, jobs installed but switched OFF
#   bash scripts/install.sh --uninstall
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
AGENTS="$HOME/Library/LaunchAgents"
LABELS=(com.jobhunt-autopilot.dashboard com.jobhunt-autopilot.local com.jobhunt-autopilot.social)

if [ "${1:-}" = "--uninstall" ]; then
  for l in "${LABELS[@]}"; do
    launchctl bootout "gui/$(id -u)/$l" 2>/dev/null || true
    rm -f "$AGENTS/$l.plist"
  done
  echo "Removed the launchd jobs. Your profile.json, data/ and autopilot/state/ are untouched."
  exit 0
fi

[ "$(uname)" = "Darwin" ] || { echo "The background jobs use launchd (macOS). On Linux, run the scripts in autopilot/ from cron instead (see docs/linux.md)."; exit 1; }
command -v python3 >/dev/null || { echo "python3 not found"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10+ is required"; exit 1; }
command -v npx >/dev/null || echo "warning: npx (Node.js 18+) not found. The browser jobs need it; the job boards and dashboard do not."

echo "1/4 Python venv (.venv)"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "2/4 Profile"
if [ ! -f profile.json ]; then
  cp profile.example.json profile.json
  echo "   created profile.json from the example. Fill it in before switching anything on."
fi
mkdir -p data autopilot/state
# launchd starts jobs with a bare PATH; remember this shell's so npx / node are found later.
printf 'export PATH="%s"\n' "$PATH" > .autopilot-env

echo "3/4 launchd jobs"
mkdir -p "$AGENTS"
plist() {  # label script interval(0 = keep alive)
  local label=$1 script=$2 every=$3
  {
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
    echo '<plist version="1.0"><dict>'
    echo "<key>Label</key><string>$label</string>"
    echo "<key>ProgramArguments</key><array><string>/bin/bash</string><string>$REPO/autopilot/$script</string></array>"
    echo "<key>WorkingDirectory</key><string>$REPO</string>"
    if [ "$every" = 0 ]; then echo '<key>KeepAlive</key><true/>'; else echo "<key>StartInterval</key><integer>$every</integer>"; fi
    echo '<key>RunAtLoad</key><true/>'
    echo "<key>StandardOutPath</key><string>$REPO/data/launchd.log</string>"
    echo "<key>StandardErrorPath</key><string>$REPO/data/launchd.log</string>"
    echo '</dict></plist>'
  } > "$AGENTS/$label.plist"
}
plist com.jobhunt-autopilot.dashboard run_dashboard.sh 0
plist com.jobhunt-autopilot.local run_local_draft.sh 1800
plist com.jobhunt-autopilot.social run_social_draft.sh 3600
# Only the dashboard starts now. The two jobs stay off until you switch them on in the dashboard.
launchctl bootout "gui/$(id -u)/com.jobhunt-autopilot.dashboard" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$AGENTS/com.jobhunt-autopilot.dashboard.plist"

echo "4/4 Check"
.venv/bin/python3 autopilot/candidate.py --check || true
echo
echo "Dashboard: http://127.0.0.1:8787"
echo "Next: fill in profile.json, add a Gmail app password (see README), then switch jobs on from the dashboard."
