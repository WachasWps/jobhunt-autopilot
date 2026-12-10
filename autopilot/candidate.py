#!/usr/bin/env python3
"""Who you are. Every name, fact, number and sentence the automation sends comes from profile.json at the repo root.

    cp profile.example.json profile.json     # then edit it; profile.json is gitignored

Nothing about the candidate is hardcoded in the code. If profile.json is missing, the fictional example profile
is loaded so you can try the dashboard and dry runs, and every sending path refuses to run (see require_real()).

    python3 autopilot/candidate.py --check     # validates your profile.json and prints what is missing
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.abspath(os.environ.get('AUTOPILOT_PROFILE') or os.path.join(ROOT, 'profile.json'))
EXAMPLE = os.path.join(ROOT, 'profile.example.json')


def _load():
    path = PATH if os.path.exists(PATH) else EXAMPLE
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    data['_path'] = path
    data['_is_example'] = path == EXAMPLE
    return data


P = _load()


class ExampleProfile(RuntimeError):
    pass


def require_real():
    """Called before anything is sent, submitted or messaged."""
    if P['_is_example']:
        raise ExampleProfile('profile.json not found: copy profile.example.json to profile.json and fill it in. '
                             'The example profile can only be used for dry runs.')


def get(path, default=None):
    """get('education.grad_year') -> value, or default."""
    cur = P
    for part in path.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


# ---------------------------------------------------------------- identity
FIRST = get('name.first', '')
LAST = get('name.last', '')
FULL = f'{FIRST} {LAST}'.strip()
EMAIL = get('email', '')
PHONE = get('phone', '')
CITY = get('city', '')
COUNTRY = get('country', '')
LINKS = get('links', {}) or {}


def signature():
    return get('messages.signature') or FULL


def city_key():
    """The key of your home city in `search_locations` (on-site there is fine), or ''."""
    return get('home_city_key', '') or ''


# ---------------------------------------------------------------- domains (what you have built, per kind of role)
def domains():
    """Ordered list of (key, compiled regex, entry). The last one should be your broadest fallback domain."""
    out = []
    for d in get('domains', []) or []:
        out.append((d['key'], re.compile(d['match'], re.I), d))
    return out


def domain(key):
    for k, _, d in domains():
        if k == key:
            return d
    return {}


def domain_keys():
    return [k for k, _, _ in domains()]


def not_my_stack():
    pat = get('not_my_stack', '')
    return re.compile(pat, re.I) if pat else re.compile(r'(?!x)x')


def employer_regex():
    """Your current employer: never DM or email them about jobs."""
    pat = get('current_job.employer_regex', '')
    return re.compile(pat, re.I) if pat else None


def resume(kind):
    """Path of the resume to attach for 'experienced', 'fresher', 'founding' or a domain key. Relative to the repo root."""
    r = get('resumes', {}) or {}
    return r.get(kind) or r.get('default', '')


# ---------------------------------------------------------------- dates
def _ym(s):
    m = re.match(r'(\d{4})-(\d{1,2})', s or '')
    return (int(m.group(1)), int(m.group(2))) if m else None


def fulltime_months(today=None):
    from datetime import date
    t = today or date.today()
    since = _ym(get('experience.fulltime_since', ''))
    if not since:
        return 0
    return max(0, (t.year - since[0]) * 12 + t.month - since[1])


def location_line(match, cities):
    """One sentence about where you are, for the location the job matched ('remote' or a city key)."""
    lines = get('messages.location', {}) or {}
    if match == 'remote':
        t = lines.get('remote', "I'm in {city}, remote works great")
    elif match == city_key():
        t = lines.get('home', "I'm based in {city}, so on-site or hybrid works")
    else:
        t = lines.get('other', "I'm in {city} and happy to move to {target}")
    target = cities.get(match, (match,))[0] if match not in ('remote', '') else ''
    return t.format(city=CITY, target=target)


# ---------------------------------------------------------------- check
REQUIRED = ['name.first', 'name.last', 'email', 'city', 'country', 'links.linkedin', 'messages.signature',
            'messages.cta', 'experience.years_total', 'availability.notice_days', 'domains', 'resumes.default']


def check():
    problems = []
    for k in REQUIRED:
        v = get(k)
        if v in (None, '', [], {}):
            problems.append(f'missing: {k}')
    for k, _, d in domains():
        for f in ('facts', 'short_fact', 'hook'):
            if not d.get(f):
                problems.append(f'domain {k}: missing {f}')
    for kind, path in ({} if P['_is_example'] else get('resumes', {}) or {}).items():
        if path and not os.path.exists(path if path.startswith('/') else os.path.join(ROOT, path)):
            problems.append(f'resume file not found: {kind} -> {path}')
    text = json.dumps(P, ensure_ascii=False)
    if re.search('[\u2014\u2013\u00b7]', text):
        problems.append('em dash, en dash or middle dot in your profile (reads as AI-written; use commas)')
    return problems


if __name__ == '__main__' and '--check' in sys.argv:
    print('profile:', P['_path'], '(EXAMPLE, fill in your own)' if P['_is_example'] else '')
    probs = check()
    for p in probs:
        print('  -', p)
    print('OK' if not probs else f'{len(probs)} problem(s)')
    sys.exit(1 if probs else 0)
