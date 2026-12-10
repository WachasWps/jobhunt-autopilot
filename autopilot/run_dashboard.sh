#!/bin/bash
# launchd job: the dashboard on http://127.0.0.1:8787 (localhost only).
. "$(dirname "$0")/_common.sh"
exec "$PY" autopilot/dashboard_server.py
