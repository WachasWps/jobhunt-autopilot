#!/usr/bin/env python3
"""Settings for the automation, edited from the dashboard (or by hand) in autopilot/state/settings.json.
Who you are lives in profile.json (candidate.py); this file is what to go after and how much to send.

locations      which roles to go after: any of 'remote' and the city keys in CITIES. 'any_location' overrides.
auto_send      when true, drafts that pass every guard in auto_send.py are emailed without waiting for a click.
daily_send_cap hard cap on automatic sends per calendar day (manual "Send" clicks in the dashboard don't count).
sources        which lead sources the background jobs read.
apply_as       'experienced' | 'fresher' | 'both' (see roles.py)
roles          role keys from roles.ROLES to target
"""
import json, os, re

STATE_DIR = os.environ.get('AUTOPILOT_STATE') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'state')
PATH = os.path.join(STATE_DIR, 'settings.json')
os.makedirs(STATE_DIR, exist_ok=True)

import candidate

# City keys come from profile.json "search_locations" (everything except "remote"): (label, regex)
CITIES = {k: (v.get('label', k), v.get('regex') or r'\b' + re.escape(v.get('label', k).lower()) + r'\b')
          for k, v in (candidate.get('search_locations', {}) or {}).items() if k != 'remote'}
LOCATION_OPTIONS = [('remote', 'Remote')] + [(k, v[0]) for k, v in CITIES.items()]

DEFAULTS = dict(
    locations=['remote'],
    any_location=False,
    auto_send=False,        # off by default: drafts wait in the dashboard until you click Send
    daily_send_cap=8,
    easy_apply=False,
    easy_apply_daily_cap=50,
    dm_enabled=False,
    dm_daily_cap=10,
    dm_followup=False,      # one message to a person who accepted the LinkedIn invitation (shares dm_daily_cap's number)
    dm_x_enabled=False,     # X DMs to hiring posts with no email
    dm_x_daily_cap=5,
    generic_inbox_daily_cap=5,
    writer='template',
    apply_as='both',
    roles=['ai', 'ml', 'fullstack', 'backend', 'frontend', 'sde', 'founding'],
    sources=dict(hn=True, linkedin_jobs=True, linkedin_feed=False, x_home=False, himalayas=True, wwr=True, linkedin=True, x=False, reddit=True),
)


def load():
    s = json.loads(json.dumps(DEFAULTS))
    if os.path.exists(PATH):
        try:
            saved = json.load(open(PATH))
            s.update({k: v for k, v in saved.items() if k in DEFAULTS})
            s['sources'] = {**DEFAULTS['sources'], **(saved.get('sources') or {})}
        except Exception:
            pass
    valid = {k for k, _ in LOCATION_OPTIONS}
    s['locations'] = [l for l in s['locations'] if l in valid] or ['remote']
    s['daily_send_cap'] = max(0, min(int(s.get('daily_send_cap') or 0), 80))  # personal Gmail: past ~80 cold emails/day risks spam flags
    s['easy_apply_daily_cap'] = max(0, min(int(s.get('easy_apply_daily_cap') or 0), 100))
    s['dm_daily_cap'] = max(0, min(int(s.get('dm_daily_cap') or 0), 25))  # per platform per day
    s['dm_x_daily_cap'] = max(0, min(int(s.get('dm_x_daily_cap') or 0), 15))  # cold X DMs from a small account get flagged fast
    if s.get('apply_as') not in ('experienced', 'fresher', 'both'):
        s['apply_as'] = 'both'
    import roles as _roles
    s['roles'] = [r for r in (s.get('roles') or []) if r in _roles.ROLES] or list(_roles.ROLES)
    return s


def save(new):
    s = load()
    for k in DEFAULTS:
        if k in new:
            s[k] = new[k]
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = PATH + '.tmp'
    json.dump(s, open(tmp, 'w'), indent=1)
    os.replace(tmp, PATH)
    return load()


def describe(s=None):
    """Plain-English location rule for prompts and the dashboard, e.g. 'fully remote, or Pune or Bengaluru'."""
    s = s or load()
    if s['any_location']:
        return f'any location in {candidate.COUNTRY or "your country"}, or fully remote'
    parts = []
    if 'remote' in s['locations']:
        parts.append('fully remote')
    cities = [CITIES[c][0] for c in s['locations'] if c in CITIES]
    if cities:
        parts.append('on-site or hybrid in ' + ' or '.join(cities))
    where = ', or '.join(parts)
    import roles as _roles
    who = dict(experienced='as experienced', fresher='as a fresher', both='as fresher or experienced, per job')[s.get('apply_as', 'both')]
    what = 'all roles' if len(s.get('roles') or []) == len(_roles.ROLES) else ', '.join(_roles.ROLES[r]['label'] for r in s.get('roles') or [])
    return f'{where}; {what}; {who}'


def settings_hash(s=None):
    s = s or load()
    return json.dumps([sorted(s['locations']), s['any_location'], s.get('apply_as'), sorted(s.get('roles') or [])])


def city_regex(key):
    return re.compile(CITIES[key][1], re.I)
