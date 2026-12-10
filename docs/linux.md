# Linux (cron)

The scripts are plain bash and Python; only the scheduler and the desktop notifications are macOS-specific.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp profile.example.json profile.json   # fill it in
mkdir -p data
printf 'export PATH="%s"\n' "$PATH" > .autopilot-env
```

`crontab -e`:

```cron
*/30 * * * * /bin/bash /path/to/jobhunt-autopilot/autopilot/run_local_draft.sh
0 * * * *    /bin/bash /path/to/jobhunt-autopilot/autopilot/run_social_draft.sh
@reboot      /bin/bash /path/to/jobhunt-autopilot/autopilot/run_dashboard.sh
```

The dashboard's on/off switches and interval buttons call `launchctl`, so on Linux they do nothing: comment a cron line out to switch a job off. Everything else (Review, Send, Settings, Applications, Logs) works the same.
