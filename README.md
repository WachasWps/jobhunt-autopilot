# jobhunt-autopilot

[![ci](https://github.com/WachasWps/jobhunt-autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/WachasWps/jobhunt-autopilot/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![no api keys](https://img.shields.io/badge/AI%20API%20keys-none%20needed-2ea44f)

**A job hunt that runs itself on your Mac, in your own Chrome, while you sleep.**

Every hour it reads fresh hiring posts on LinkedIn, X, Reddit, Hacker News and remote job boards, drops the ones you would be rejected from, writes a short honest cold email to the person who posted, applies through LinkedIn Easy Apply, messages the hiring manager right after you apply, and watches your Gmail for replies. You get one local dashboard to review, send, and see what is working.

- **No AI API keys, no tokens, no cloud.** The default writer is a template built from your own facts. A local model is optional.
- **Your real browser.** LinkedIn, X and Reddit are read through your logged-in Chrome (via [browser-mcp](https://browsermcp.dev)), not a headless bot with a fake profile.
- **Nothing made up.** Every sentence about you comes from one file you write, `profile.json`. Unknown form questions are never guessed: the application is discarded and the question is saved for you to answer once.
- **Off until you switch it on.** Auto-send, Easy Apply and DMs all start disabled, with daily caps, and every run stops itself on the first captcha or "unusual activity" page.

![dashboard overview](docs/img/overview.png)

## Try it in one minute (fake data, sends nothing)

```bash
git clone https://github.com/WachasWps/jobhunt-autopilot && cd jobhunt-autopilot
python3 scripts/demo.py          # open http://127.0.0.1:8790
```

The demo uses a fictional candidate and made-up job posts, but the drafts on the Review tab are written by the real writer. That is exactly what your emails will look like:

![review tab](docs/img/review.png)

## Why it gets replies

This was built and tuned during a real job hunt (about 50 applications a day for several weeks). A few things the numbers made obvious:

| What | Reply rate seen |
|---|---|
| Cold email to a named person (founder, hiring manager) | 11 to 18% |
| Cold email to `careers@` / `info@` style inboxes | about 3% |
| Easy Apply alone | low, unless someone looks at it |

So the automation is built around reaching **a person**:

1. **The poster, not the inbox.** When a LinkedIn job shows who posted it, that person gets a short connection note. Generic inboxes are capped per day.
2. **Apply, then say so.** After every Easy Apply, the job's poster gets: *"Hi Priya, I just applied to your Backend Engineer opening at Acme. ... Would really appreciate a look at my application."* When they accept, one short follow-up offers a resume or a 15 minute call.
3. **Fresh posts only.** Jobs from the last 24 hours, hiring posts from the last few days. Being in the first 20 applicants matters more than a perfect cover letter.
4. **Short and specific.** Under 110 words, one concrete thing you built that matches what they need, one line on location, one question. No "I hope this email finds you well".
5. **Filtered hard.** Senior titles, "5+ years", US-only remote, unpaid and equity-only, staffing agencies, job reposters, roles in a stack you never used, and anyone you already contacted are dropped before anything is written.

## What runs, and when

```mermaid
flowchart LR
  subgraph every30["every 30 min, no browser"]
    B[HN Who is hiring<br/>Himalayas, We Work Remotely] --> T
  end
  subgraph every60["every hour, your Chrome"]
    L[LinkedIn jobs + posts<br/>X, Reddit, your feeds] --> T
  end
  T[Rules: location, seniority,<br/>stack, pay, agencies, dedupe] --> F[Find a published email<br/>company site, job page, GitHub]
  F --> W[Write from profile.json]
  W --> R{Auto-send on?}
  R -- no --> D[Dashboard: you click Send]
  R -- yes, passes lint --> G[Gmail]
  D --> G
  L --> E[Easy Apply<br/>answers from profile.json]
  E --> P[Note to the job poster]
  T --> P
  P --> FU[One follow-up after they accept]
  G --> TR[Tracker: replies, rejections,<br/>next steps, bounces]
```

| Piece | File | What it does |
|---|---|---|
| Job boards | `autopilot/draft_local.py` | HN, Himalayas, We Work Remotely over plain HTTP. |
| Social | `autopilot/draft_social.py` | LinkedIn jobs and posts, X, Reddit, your home feeds, in your Chrome. |
| Rules | `autopilot/judge.py` | Every filter, plus the template writer. `--selftest` runs the regression cases. |
| Email finder | `autopilot/finder.py` | Only addresses the company publishes itself, MX-checked. |
| Easy Apply | `autopilot/easy_apply.py` | Fills LinkedIn forms from rules. No rule for a required question = discard, never guess. |
| DMs | `autopilot/dm_outreach.py` | Connection notes to job posters, one follow-up after accept, optional X DMs. |
| Send | `autopilot/auto_send.py`, `gmail_tool.py` | Lint, then send through Gmail SMTP with an app password. |
| Tracker | `autopilot/app_tracker.py` | Matches every application to Gmail: replied, rejected, next step, bounced. |
| Dashboard | `autopilot/dashboard_server.py` | Localhost only, standard library only. |

More detail: [docs/how-it-works.md](docs/how-it-works.md).

## Set it up for yourself (about 20 minutes)

You need macOS (the schedule uses launchd; Linux works with cron, see [docs/linux.md](docs/linux.md)), Python 3.10+, Node 18+, Google Chrome and a Gmail account.

```bash
bash scripts/install.sh
```

That creates the venv, copies `profile.example.json` to `profile.json`, and starts the dashboard at http://127.0.0.1:8787 with every job switched off. Then:

1. **Fill in `profile.json`.** Your contact details, what you built (one short paragraph per kind of role), salary band, notice period, where you want to work. Every field is explained in [docs/profile.md](docs/profile.md). Check it with `python3 autopilot/candidate.py --check`.
2. **Add your resume** to `resumes/` and point `profile.json` at it.
3. **Gmail app password.** Turn on 2-Step Verification, create an app password at myaccount.google.com/apppasswords, and save it:
   ```bash
   printf '%s' 'your app password' > ~/.gmail-app-pass && chmod 600 ~/.gmail-app-pass
   ```
4. **Chrome.** Install the [browser-mcp extension](https://browsermcp.dev) and stay logged in to LinkedIn (and X, Reddit if you want them). The scripts start the server with `npx` and use their own tab group.
5. **Switch things on** from the dashboard: job boards first, review a day of drafts by hand, then turn on the LinkedIn job, Easy Apply, DMs and auto-send one at a time.

Uninstall the background jobs any time with `bash scripts/install.sh --uninstall`.

## Safety and limits

- **Use your own account, at your own risk.** LinkedIn and X do not allow automated access in their terms, and they can restrict accounts that act like bots. This project keeps a small footprint (a few searches per run, daily caps, pauses between actions, X DMs and follow-ups only between 9:00 and 21:00) and stops a platform for the run on the first captcha, login wall or checkpoint page. It never retries through a block. Nothing here bypasses captchas.
- **Daily caps** (dashboard, Settings): cold emails (max 80, Gmail starts flagging above that), generic inboxes, Easy Apply (LinkedIn has its own limit too), LinkedIn notes, X DMs.
- **One message per person.** Everyone contacted is recorded; nobody gets a second cold email or a second note. Companies that already replied are never cold-messaged again.
- **Your data stays on your machine.** `profile.json`, `data/`, `autopilot/state/` and `resumes/` are gitignored. The only network calls are to the sites you enable and to Gmail.
- **Replies are yours.** It finds and tracks replies; it never answers them.

## Run pieces by hand

```bash
.venv/bin/python3 autopilot/draft_local.py --limit 5            # job boards -> drafts
.venv/bin/python3 autopilot/easy_apply.py --dry-run --max 3     # fills forms, discards at the end
.venv/bin/python3 autopilot/dm_outreach.py --dry-run            # types notes, never clicks Send
.venv/bin/python3 autopilot/gmail_tool.py replies               # replies from anyone you contacted
.venv/bin/python3 autopilot/gmail_tool.py due --min-days 5      # who is due a follow-up
.venv/bin/python3 autopilot/judge.py --selftest                 # filter regression cases
```

## Contributing

Bug reports with the job post text that slipped through (or got wrongly dropped) are the most useful thing you can send: they become new `--selftest` cases. Also welcome: new job sources, Easy Apply question rules, and Linux/Windows schedulers. See [CONTRIBUTING.md](CONTRIBUTING.md). Run `python3 -m pytest -q` before opening a PR.

Related: [jobhunt-playbook](https://github.com/WachasWps/jobhunt-playbook), the human-in-the-loop version, where a coding agent tailors a resume per job and you click every Submit.

If it lands you an interview, a star helps the next person find it.

## License

MIT. Copyright (c) 2026 Wachas Pati.
