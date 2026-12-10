#!/usr/bin/env python3
"""Find a PUBLISHED email for a hiring post that didn't include one, the way a session does by hand
(the company's own site, its job page, its GitHub). Plain HTTP + dig, no model, no login.

1. Company website: links in the post (lnkd.in short links are expanded), else a plain domain written in
   the text, else the company named in the poster's headline ("Co-founder at Navige") tried as
   name.ai/.com/.io/... and accepted only if that site's title or text contains the name.
2. Email: the homepage and its careers/jobs/contact/about/team pages are read, and only addresses on the
   company's own domain that the company itself publishes are kept (mailto links, plain text, Cloudflare-
   protected ones decoded). Never a guessed firstname@domain.
3. Ranking: careers/jobs/hiring/talent > founders/ceo/cto > hello/team/contact/info. support, privacy,
   legal, security, billing, sales, noreply and similar are never used.
4. The domain must have an MX record.

    find_email(post) -> dict(email, found_on, domain) or None
    python3 finder.py "<post text>" [headline]      # manual test
"""
import html, re, subprocess, urllib.request
from urllib.parse import urljoin, urlparse

UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36',
      'Accept': 'text/html,application/xhtml+xml', 'Accept-Language': 'en'}
NOT_COMPANY = re.compile(
    r'(^|\.)(linkedin|lnkd|x|twitter|t|reddit|redd|news\.ycombinator|ycombinator|workatastartup|wellfound|angel|github|gitlab|'
    r'google|goo|forms\.gle|docs\.google|notion|calendly|cal|typeform|tally|airtable|bit|tinyurl|youtube|youtu|medium|substack|'
    r'greenhouse|lever|ashbyhq|workable|breezy|recruitee|smartrecruiters|bamboohr|rippling|gem|jobvite|teamtailor|personio|'
    r'instagram|facebook|discord|telegram|t\.me|wa\.me|whatsapp|apple|play\.google|imgur|loom|figma|vercel|netlify|'
    r'indeed|naukri|glassdoor|monster|instahyre|cutshort|hirist|internshala|remoteok|weworkremotely|himalayas|remotive|'
    r'builtin|otta|welcometothejungle|jobs\.ashbyhq|apply\.workable)\.[a-z.]+$', re.I)
BARE_DOMAIN = re.compile(r'\b((?:[a-z0-9-]+\.)+(?:ai|com|io|co|dev|app|tech|so|in|net|org|xyz|sh|gg|inc|studio|health|finance|run|build|works|tools|cloud))\b', re.I)
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')
GOOD = [(re.compile(r'^(careers?|jobs?|hiring|talent|recruit(ing|ment)?|join(us)?|work|apply|people|hr)\b', re.I), 3),
        (re.compile(r'^(founders?|ceo|cto|team|founder)\b', re.I), 2),
        (re.compile(r'^(hello|hi|hey|contact|info|admin|office|general)\b', re.I), 1)]
BAD = re.compile(r'^(support|help|privacy|legal|security|abuse|billing|invoice|accounts?|sales|marketing|press|media|pr|noreply|no-reply|'
                 r'donotreply|postmaster|webmaster|dpo|gdpr|compliance|feedback|partners?|investors?|ir|unsubscribe|bugs?|status|store|shop|orders?|'
                 r'accommodations?|accessibility|ada|returns|refunds?|events?|newsletter|careers-noreply|jobs-noreply|soc|noc|incidents?|alerts?|'
                 r'vulnerab\w*|disclosure|reports?|ops|devops|it|helpdesk|service|care|customers?|success)\b', re.I)
# a job board's own inbox is not the hiring company (jobs@remotestack.in came from a board's repost)
JOB_BOARD_DOMAIN = re.compile(r'^[a-z0-9-]*(jobs?|hiring|careers?|remote|talent|recruit|staffing|hire|vacanc)[a-z0-9-]*\.', re.I)
PATHS = ['', '/careers', '/jobs', '/join', '/join-us', '/work-with-us', '/contact', '/contact-us', '/about', '/about-us', '/company', '/team']


def _get(url, timeout=8, limit=600_000):
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if 'html' not in (r.headers.get('Content-Type') or 'text/html'):
                return r.geturl(), ''
            return r.geturl(), r.read(limit).decode('utf-8', 'ignore')
    except Exception:
        return url, ''


def _host(u):
    h = urlparse(u if '://' in u else 'https://' + u).netloc.lower().split(':')[0]
    return h[4:] if h.startswith('www.') else h


def _root(host):
    parts = host.split('.')
    if len(parts) > 2 and parts[-2] in ('co', 'com', 'org', 'net') and len(parts[-1]) == 2:
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


def _expand(url):
    """lnkd.in / t.co pages hold the real link in their HTML; follow one hop."""
    final, body = _get(url, timeout=6, limit=80_000)
    if body and _host(final) in ('lnkd.in', 't.co'):
        m = re.search(r'href="(https?://(?!lnkd\.in|t\.co)[^"]+)"', body)
        if m:
            return html.unescape(m.group(1))
    return final


def company_domains(text, headline=''):
    """[(domain, guessed)]. guessed=True when the domain came from a company NAME, not a link in the post;
    such a site must then prove it is the same company (see same_company)."""
    found = []
    for u in re.findall(r'https?://[^\s)>\]"\'<,|]+', text or ''):
        u = u.rstrip('.,;:!?')
        if _host(u) in ('lnkd.in', 't.co', 'bit.ly', 'tinyurl.com'):
            u = _expand(u)
        h = _host(u)
        if h and not NOT_COMPANY.search(h):
            found.append((_root(h), False))
    if not found:
        for d in BARE_DOMAIN.findall(text or ''):
            h = _host(d)
            if not NOT_COMPANY.search(h) and not EMAIL_RE.search(d):
                found.append((_root(h), False))
    if not found and headline:
        m = re.search(r'(?:\bat\b|@)\s*([A-Z][\w.&-]{1,30}(?:\s[A-Z][\w&-]{1,20})?)', headline)
        if m:
            found += [(d, True) for d in guess_domain(m.group(1), text)]
    seen, out = set(), []
    for d, g in found:
        if d not in seen:
            seen.add(d)
            out.append((d, g))
    return out[:3]


STOP = set('about with this that from have will your their they what which while where would could should these those other into using '
           'build building team teams work working role company engineer engineering software experience strong across ability years '
           'remote within based including looking skills'.split())


def _tokens(t):
    return {w for w in re.findall(r'[a-z][a-z0-9-]{4,}', (t or '').lower()) if w not in STOP}


def guess_domain(name, context=''):
    """Company name -> up to 3 websites that carry the name (name.ai/.com/..., 'Foo AI' -> foo.ai, getfoo.com,
    hifoo.com...). A name alone is weak evidence (fello.com is a logistics firm, the real-estate Fello is
    hifello.com), so find_email only uses a guessed site that also passes same_company()."""
    name = re.sub(r',?\s+(inc|llc|ltd|limited|pvt|private|gmbh|corp|corporation|technologies|operations|labs?|hq)\.?$', '', (name or '').strip(), flags=re.I)
    words = re.findall(r'[a-z0-9]+', name.lower())
    if not words or len(''.join(words)) < 3:
        return ''
    cands = []
    if len(words) > 1 and words[-1] in ('ai', 'io', 'app', 'dev'):
        cands += [f"{''.join(words[:-1])}.{words[-1]}", f"{''.join(words[:-1])}.com"]
    cands += [f"{''.join(words)}.{t}" for t in ('com', 'ai', 'io', 'co', 'dev', 'app', 'in', 'so', 'tech')]
    j = ''.join(words)
    cands += [f'{pre}{j}.com' for pre in ('get', 'hi', 'try', 'use', 'join')] + [f'{j}hq.com', f'{j}app.com']
    if len(words) > 1:
        cands += [f'{words[0]}.com', f'{words[0]}.ai', '-'.join(words) + '.com']
    want = _tokens(context[:2500])
    hits = []
    for d in dict.fromkeys(cands):
        if len(hits) >= 3:
            break
        final, body = _get(f'https://{d}', timeout=5, limit=200_000)
        if not body or NOT_COMPANY.search(_host(final)):
            continue
        flat = re.sub(r'[^a-z0-9]', '', body[:60000].lower())
        if ''.join(words) not in flat:
            continue
        if want and len(want & _tokens(re.sub(r'<[^>]+>', ' ', body))) < 4:
            continue
        r = _root(_host(final))
        if r not in hits:
            hits.append(r)
    return hits


def _visible(body):
    body = re.sub(r'(?is)<(script|style|noscript)[^>]*>.*?</\1>', ' ', body)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', body))).lower()


def _shingles(t, n=4):
    w = re.findall(r'[a-z0-9]+', (t or '').lower())
    return {' '.join(w[i:i + n]) for i in range(len(w) - n + 1)}


GENERIC_4 = re.compile(r'^(we are looking for|you will be responsible|as a|in a fast|the ability to|years of experience|'
                       r'join our team|equal opportunity|is looking for|we are a|you will work)')


def same_company(post, site_text):
    """A guessed site is the hiring company only if it shows this job: the role title appears on it, or it
    shares >= 3 four-word phrases with the job text (job boards copy the company's own "about" copy)."""
    title = re.sub(r'[^a-z0-9 ]', ' ', (post.get('title') or '').lower()).strip()
    title = re.sub(r'\s+', ' ', re.sub(r'\b(remote|contract(or|ual)?|full ?time|india)\b', ' ', title)).strip()
    flat = re.sub(r'[^a-z0-9 ]', ' ', site_text)
    flat = re.sub(r'\s+', ' ', flat)
    if len(title) >= 8 and title in flat:
        return True
    job = {g for g in _shingles((post.get('text') or '')[:3000]) if not GENERIC_4.match(g)}
    return len(job & _shingles(flat[:400_000])) >= 3


def _cf_decode(hexstr):
    try:
        k = int(hexstr[:2], 16)
        return ''.join(chr(int(hexstr[i:i + 2], 16) ^ k) for i in range(2, len(hexstr), 2))
    except Exception:
        return ''


def emails_on_site(domain):
    """Published addresses on the company's own domain -> ({email: page_url}, visible text of pages read)."""
    out, texts = {}, []
    base = f'https://{domain}'
    pages = list(PATHS)
    for i, path in enumerate(pages):
        if len(out) >= 6 or i > 9:
            break
        final, body = _get(base + path)
        if not body:
            continue
        if i == 0:  # add careers/contact links the homepage itself points to
            for href in re.findall(r'href="([^"#]+)"', body)[:400]:
                if re.search(r'career|jobs|join|contact|about|team|hiring', href, re.I):
                    u = urljoin(final, href)
                    if _root(_host(u)) == _root(domain):
                        p = urlparse(u).path or '/'
                        if p not in pages:
                            pages.insert(1, p)
        texts.append(_visible(body)[:120_000])
        if re.search(r'privacy|terms|legal|cookie|gdpr|policy|dpa\b', urlparse(final).path, re.I):
            continue  # a privacy page lists the privacy/info inbox, not someone who hires
        text = html.unescape(body)
        cands = set(EMAIL_RE.findall(text))
        cands |= {_cf_decode(h) for h in re.findall(r'data-cfemail="([0-9a-f]+)"', body)}
        for e in cands:
            e = e.strip('.').lower()
            local, _, dom = e.partition('@')
            if not dom or re.search(r'\.(png|jpe?g|gif|svg|webp)$', e) or _root(dom) != _root(domain):
                continue
            out.setdefault(e, final)
    return out, ' '.join(texts)


PERSON_PAGE = re.compile(r'career|jobs?|join|team|about|hiring|work-with', re.I)


def rank(email, page=''):
    local = email.split('@')[0]
    if BAD.search(local):
        return -1
    for pat, score in GOOD:
        if pat.search(local):
            return score
    # anything else must look like a person's name AND sit on a careers/team/about page
    # (soc-incidents@ on a homepage footer is not someone to cold email)
    if re.fullmatch(r'[a-z]{2,15}(\.[a-z]{1,15})?', local) and PERSON_PAGE.search(page or ''):
        return 0
    return -1


def has_mx(domain):
    try:
        r = subprocess.run(['dig', '+short', 'MX', domain], capture_output=True, text=True, timeout=8)
        return bool(r.stdout.strip())
    except Exception:
        return False


JOB_PAGE = re.compile(r'linkedin\.com/jobs/view|jobs\.ashbyhq\.com|jobs\.lever\.co|greenhouse\.io|apply\.workable\.com|wellfound\.com/jobs|ycombinator\.com/companies/.+/jobs', re.I)
FREEMAIL = {'gmail.com', 'googlemail.com', 'yahoo.com', 'outlook.com', 'hotmail.com', 'icloud.com', 'proton.me', 'protonmail.com', 'live.com'}


def emails_on_job_pages(text):
    """Apply emails written in a linked job description (how join@navige.ai was found)."""
    out = {}
    for u in re.findall(r'https?://[^\s)>\]"\'<,|]+', text or '')[:6]:
        u = u.rstrip('.,;:!?')
        if _host(u) in ('lnkd.in', 't.co'):
            u = _expand(u)
        if not JOB_PAGE.search(u):
            continue
        final, body = _get(u, limit=400_000)
        for e in set(EMAIL_RE.findall(html.unescape(body))):
            e = e.strip('.').lower()
            dom = e.split('@')[1]
            if dom in FREEMAIL or NOT_COMPANY.search(dom) or re.search(r'\.(png|jpe?g|gif|svg|webp)$', e):
                continue
            out.setdefault(e, final)
    return out


_CACHE = {}


UNRELATED = re.compile(r'creativecommons|w3\.org|schema\.org|sentry|wixpress|godaddy|cloudflare|google|example|domain\.com|'
                       r'email\.com|yourcompany|company\.com|gravatar|wordpress|github', re.I)


def _belongs(email, post):
    """A job-page email must look like the hiring company's own (Nov 18: info@creativecommons.org was taken from
    licence text on NevoPlay's job page). With a company name, the email's domain must share a name token."""
    dom = email.split('@')[1].lower()
    if UNRELATED.search(dom):
        return False
    name = re.sub(r'[^a-z0-9 ]', ' ', (post.get('company') or post.get('headline') or '').lower())
    toks = [t for t in name.split() if len(t) >= 4 and t not in ('technologies', 'solutions', 'private', 'limited', 'labs', 'group', 'india')]
    root = _root(dom).split('.')[0]
    return not toks or any(t in root or root in t for t in toks)


def find_email(post):
    """post: dict(text, headline, company?). company (from a job board) is used when the text has no link."""
    found = emails_on_job_pages(post.get('text', ''))
    best = sorted(((rank(e, page), e, page) for e, page in found.items() if rank(e, page) >= 0), reverse=True)
    best = [b for b in best if not JOB_BOARD_DOMAIN.search(b[1].split('@')[1]) and _belongs(b[1], post)]
    if best and has_mx(best[0][1].split('@')[1]):
        return dict(email=best[0][1], found_on=best[0][2], domain=best[0][1].split('@')[1])
    domains = company_domains(post.get('text', ''), post.get('headline', ''))
    if not domains and post.get('company'):
        domains = [(d, True) for d in guess_domain(post['company'], post.get('text', ''))]
    for domain, guessed in domains:
        if JOB_BOARD_DOMAIN.search(domain):
            continue
        if domain not in _CACHE:
            _CACHE[domain] = emails_on_site(domain)
        found, site_text = _CACHE[domain]
        if guessed and not same_company(post, site_text):
            continue
        best = sorted(((rank(e, page), e, page) for e, page in found.items() if rank(e, page) >= 0), reverse=True)
        if best and has_mx(best[0][1].split('@')[1]):
            return dict(email=best[0][1], found_on=best[0][2], domain=domain, guessed=guessed)
    return None


if __name__ == '__main__':
    import json, sys
    print(json.dumps(find_email(dict(text=sys.argv[1], headline=sys.argv[2] if len(sys.argv) > 2 else '')), indent=1))
