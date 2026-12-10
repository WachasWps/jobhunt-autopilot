# How it works

Everything runs on your machine. Three launchd jobs, one dashboard, plain JSON and CSV files.

## The three jobs

| launchd label | Script | Default schedule | Needs |
|---|---|---|---|
| `com.jobhunt-autopilot.dashboard` | `autopilot/run_dashboard.sh` | always on | nothing |
| `com.jobhunt-autopilot.local` | `autopilot/run_local_draft.sh` | every 30 min (when on) | internet, Gmail app password for the tracker |
| `com.jobhunt-autopilot.social` | `autopilot/run_social_draft.sh` | every 60 min (when on) | Chrome with browser-mcp, logged in |

Switch each job on or off and change its interval from the dashboard. Each job holds a lock, so a "Run now" never overlaps a scheduled run. A run still holding the lock after 3 hours is ended and replaced, and every step has its own time limit, so one frozen step cannot block the schedule for days.

## One hourly social run

```mermaid
sequenceDiagram
    autonumber
    participant L as launchd
    participant S as draft_social.py
    participant C as Your Chrome (browser-mcp)
    participant J as judge.py
    participant F as finder.py
    participant G as Gmail
    participant E as easy_apply.py
    participant D as dm_outreach.py
    L->>S: run_social_draft.sh
    S->>C: LinkedIn jobs (last 24 h), hiring posts, X, Reddit
    C-->>S: posts
    S->>J: triage (location, seniority, stack, pay, agency, dedupe)
    J->>F: posts with no email
    F-->>J: email the company publishes, or none
    J-->>S: candidates + job posters for DMs
    S->>S: write drafts from profile.json
    S->>G: send only if auto-send is on and lint passes
    L->>E: Easy Apply (if on)
    E->>C: open job, fill every step from rules, submit
    E->>D: queue the job's poster
    L->>D: DMs (if on)
    D->>C: connection note to posters, one follow-up after accept
```

## Rules before writing

`judge.triage` drops, in order:

1. Recruiters, staffing agencies, job aggregators and people posting their own availability.
2. Locations you did not pick (remote posts locked to another country or to US hours count as not remote).
3. Senior roles: senior titles, `4+ years`, `5-8 years`, staff, principal, lead.
4. Unpaid, equity-only, deferred pay, internships, rates under $25/h.
5. Posts with no email that the finder could not resolve to an address the company publishes (kept as DM leads).
6. Personal Gmail addresses of people who do not own the company (job reposters).
7. Anyone already contacted, by email, domain or post URL.

Then `classify` maps the title to one of your `domains`, or `other` (a stack you never used, or not engineering), which is dropped.

## Where things are written

| Path | What |
|---|---|
| `data/COLD-local-<source>-<date>.json` and `.md` | Draft batches. The dashboard Review tab reads these. |
| `data/applications.csv` | One row per email, Easy Apply and DM. |
| `data/local-run.log` | One line per source per run. The dashboard Logs tab. |
| `autopilot/state/settings.json` | Dashboard settings. |
| `autopilot/state/runs.jsonl` | Per-run counts (posts, candidates, why each was dropped). |
| `autopilot/state/seen_posts.json` | Every post judged, so nothing is judged twice. |
| `autopilot/state/easy_apply.json`, `easy_apply_unknown.json` | Easy Apply results, and questions with no rule. |
| `autopilot/state/dm_leads.json`, `dm_sent.json` | People to message and everyone already messaged. |
| `autopilot/state/applications.json` | The tracker's view of every application, matched to Gmail. |

## Easy Apply questions with no rule

When a required question has no rule in `easy_apply.answer()`, the application is discarded (never guessed) and the question is added to `autopilot/state/easy_apply_unknown.json` with a count. Look at the most frequent ones every few days and either add the answer to `profile.json` or add a rule. Open an issue with the question text if it is common: it probably affects everyone.

## Writer: template or local model

The default writer (`judge.draft_template`) is instant and deterministic: greeting, one line about their post, your domain `facts`, your location line, your call to action, your signature. Setting the dashboard writer to `local_model` uses a llama.cpp server on `127.0.0.1:18080` (see `autopilot/local_llm.py`) to decide fit and write the email from `llm_facts`. The template is what most people should use: it cannot invent anything.
