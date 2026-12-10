# Contributing

Thanks for helping. The most useful contributions, in order:

1. **Filter fixes with the post that broke them.** A job post that got through when it should not have (or the reverse). Add it to `SELFTEST` in `autopilot/judge.py`, make `python3 autopilot/judge.py --selftest` pass, open a PR. Remove names and emails from the post text.
2. **Easy Apply rules.** Questions from your `autopilot/state/easy_apply_unknown.json` that many forms ask. Answers must come from `profile.json`, never be hardcoded, and never inflate (unknown skill = 0 years).
3. **New job sources.** A fetcher returns a list of `{source, author, headline, created, text, url}`; see `autopilot/fetch_boards.py`. Public APIs and plain HTTP where the site allows it; anything that needs a login goes through `mcp_browser.Browser` and must stop on `social_sources.Checkpoint`.
4. **Schedulers for Linux and Windows**, and anything that makes setup shorter.

## Rules for every PR

- `python3 -m pytest -q` passes (CI runs it on Python 3.10 and 3.13, Linux and macOS).
- Nothing about a real person in the diff: no emails, names, phone numbers, tokens, real profile values. Tests use `profile.example.json` (a fictional candidate).
- Nothing personal hardcoded in code: everything about the candidate comes from `profile.json` through `autopilot/candidate.py`.
- New sending behavior is off by default and has a daily cap.
- No em dashes, en dashes or middle dots in text. They make messages read as machine-written, and a test checks for them.
- Keep the standard library where you can. The dashboard and job boards run without any pip install.

## Running locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python3 -m pytest -q
python3 scripts/demo.py     # dashboard with fake data on :8790
```
