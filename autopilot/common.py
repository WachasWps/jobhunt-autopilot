"""Shared paths and the "already contacted" index (so nobody is emailed twice)."""
import csv, glob, json, os, re
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get('AUTOPILOT_DATA') or os.path.join(ROOT, 'data')   # drafts, logs, applications.csv (gitignored)
os.makedirs(OUT, exist_ok=True)
APPLIED = os.path.join(OUT, 'applications.csv')
APPLIED_HEADER = ['date', 'company', 'role', 'location', 'url', 'resume_used', 'status', 'notes']
if not os.path.exists(APPLIED):
    with open(APPLIED, 'w', newline='', encoding='utf-8') as _f:
        csv.writer(_f).writerow(APPLIED_HEADER)

import candidate  # noqa: E402
ME = candidate.EMAIL

# Domains that host many companies' posts; never treat them as "the company".
GENERIC = {'gmail.com', 'googlemail.com', 'outlook.com', 'hotmail.com', 'yahoo.com', 'proton.me', 'protonmail.com',
           'linkedin.com', 'x.com', 'twitter.com', 'reddit.com', 'news.ycombinator.com', 'ycombinator.com',
           'workatastartup.com', 'wellfound.com', 'builtin.com', 'github.com', 'jobs.ashbyhq.com', 'jobs.lever.co',
           'job-boards.greenhouse.io', 'boards.greenhouse.io', 'forms.gle', 'docs.google.com', 'binary.so', 'jobs.gem.com',
           'olibr.com', 'jobfound.org', 'weekday.works', 'instahyre.com', 'naukri.com', 'tally.so', 'notion.site',
           'medium.com', 'substack.com', 'lnkd.in', 't.co', 'bit.ly', 'tinyurl.com', 'inc42.com', 'indianstartupnews.com',
           'careers.kula.ai', 'jobs.smartrecruiters.com', 'apply.workable.com', 'myworkdayjobs.com', 'itszia.ai', 'jobs.clanx.ai',
           'users.noreply.github.com', 'example.com'}

EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
URL_RE = re.compile(r'https?://[^\s)\]>"\'|,]+')


def norm_company(s):
    s = re.sub(r'\(.*?\)', ' ', (s or '').lower())
    return re.sub(r'[^a-z0-9]', '', s)


def domain_of(x):
    x = (x or '').strip().lower()
    if x.startswith('mailto:'):
        x = x[7:]
    if '@' in x and '/' not in x:
        d = x.split('@', 1)[1]
    else:
        d = urlparse(x if '://' in x else 'https://' + x).netloc
    d = d.split(':')[0]
    return d[4:] if d.startswith('www.') else d


def norm_url(u):
    u = (u or '').strip()
    if not u.startswith('http'):
        return ''
    p = urlparse(u)
    return (p.netloc.lower().removeprefix('www.') + p.path.rstrip('/')).lower()


def company_domain(x):
    d = domain_of(x)
    if not d or any(d == g or d.endswith('.' + g) for g in GENERIC):
        return ''
    return d


def contacted_index(exclude_file=None):
    """Return list of {company, emails, domains, where} for everything ever contacted or applied to."""
    items = []
    if os.path.exists(APPLIED):
        for row in csv.DictReader(open(APPLIED, encoding='utf-8')):
            u = row.get('url', '')
            items.append(dict(company=row.get('company', ''), emails={u[7:].lower()} if u.startswith('mailto:') else set(),
                              domains={company_domain(u)} - {''}, urls={norm_url(u)} - {''}, where='APPLIED csv'))
    files = glob.glob(f'{OUT}/COLD-*.json') + glob.glob(f'{OUT}/COLD-*.md') + glob.glob(f'{OUT}/*tracker*.csv') + glob.glob(f'{OUT}/*drafts*.json')
    for f in files:
        excl = exclude_file if isinstance(exclude_file, (list, tuple)) else [exclude_file]
        stem = os.path.splitext(os.path.abspath(f))[0].removesuffix('.sent')
        if any(e and stem == os.path.splitext(os.path.abspath(e))[0] for e in excl):
            continue
        if f.endswith('.json'):
            try:
                data = json.load(open(f, encoding='utf-8'))
            except Exception:
                data = None
            if isinstance(data, list):
                for e in data:
                    if isinstance(e, dict):
                        to = (e.get('to') or e.get('email') or '').lower()
                        items.append(dict(company=e.get('company', ''), emails={to} if '@' in to else set(),
                                          domains={company_domain(to), company_domain(e.get('source_url', ''))} - {''},
                                          urls={norm_url(e.get('source_url', ''))} - {''}, where=os.path.basename(f)))
                continue
        text = open(f, encoding='utf-8', errors='ignore').read()
        emails = {m.lower() for m in EMAIL_RE.findall(text)}
        doms = {company_domain(e) for e in emails} | {company_domain(u) for u in URL_RE.findall(text)}
        items.append(dict(company='', emails=emails, domains=doms - {''}, urls={norm_url(u) for u in URL_RE.findall(text)} - {''}, where=os.path.basename(f)))
    return items


def lookup(query, index):
    """Where has this company / email / domain / URL already shown up?"""
    q = query.strip()
    is_ref = q.startswith('http') or '@' in q or re.fullmatch(r'[\w.-]+\.[a-z]{2,}', q.lower()) is not None
    qd = company_domain(q) if is_ref else ''
    qu = norm_url(q)
    qe = q.lower()[7:] if q.lower().startswith('mailto:') else q.lower()
    qc = '' if is_ref else norm_company(q)
    hits = []
    for it in index:
        if '@' in qe and qe in it['emails']:
            hits.append((it['where'], it['company'] or qe))
        elif qd and qd in it['domains']:
            hits.append((it['where'], it['company'] or qd))
        elif qu and qu in it['urls']:
            hits.append((it['where'], it['company'] or 'same post URL'))
        elif qc and len(qc) >= 4 and it['company']:
            c = norm_company(it['company'])
            if c and (qc == c or (len(c) >= 5 and (qc in c or c in qc))):
                hits.append((it['where'], it['company']))
    return sorted(set(hits))
