#!/usr/bin/env python3
"""Reads LinkedIn/X/Reddit hiring posts through your real logged-in Chrome (mcp_browser.Browser, the same
Agent360 server Claude Code uses). Read-only: it navigates, scrolls a little so lazy-loaded results
appear, and reads the DOM. It never clicks Connect, Follow, Like, Comment, Apply, or anything that writes
to your account.

Safety rule that overrides everything else: the moment a page looks like a captcha, a login wall, or a
"verify you're human" / "unusual activity" checkpoint, that platform STOPS for this run (Checkpoint is
raised) and nothing retries. This runs unattended, so pushing through a block is not an option.

Every fetcher returns posts as {source, author, headline, created, text, url}. `url` is the post's own
permalink when the page exposes one, so drafts and the dashboard can link straight to the post.
"""
import html, json, os, re, time
from datetime import date, timedelta
from urllib.parse import quote

CHECKPOINT_MARKERS = re.compile(
    r"verify you'?re a human|let'?s do a quick security check|unusual activity|security checkpoint|"
    r"prove you'?re not a robot|complete.{0,15}captcha|checkpoint/challenge|"
    r"temporarily restricted|confirm your identity|we'?ve detected unusual|whoa there|too many requests|"
    r"rate limit exceeded|you'?ve been blocked|access denied",
    re.I)
LOGIN_WALL = dict(
    linkedin=re.compile(r'linkedin\.com/(login|authwall|uas/login|checkpoint)', re.I),
    linkedin_jobs=re.compile(r'linkedin\.com/(login|authwall|uas/login|checkpoint)', re.I),
    x=re.compile(r'x\.com/(i/flow/login|login|account/access)', re.I),
    reddit=re.compile(r'reddit\.com/(login|account/login)', re.I),
)

import candidate

# Kept small on purpose: a few broad searches per run is a smaller, less bot-like footprint than many.
# LinkedIn only renders ~3 results per search in a background tab (no lazy loading while hidden), so each
# run uses 4 searches rotated from this list: a small footprint per run, wide coverage across a day.
# All three lists come from profile.json "social_search".
LINKEDIN_QUERY_POOL = candidate.get('social_search.linkedin_posts') or ['hiring founding engineer', 'we are hiring software engineer remote']


def linkedin_queries(n=4):
    start = (int(time.time() // 7200) * n) % len(LINKEDIN_QUERY_POOL)
    return [LINKEDIN_QUERY_POOL[(start + i) % len(LINKEDIN_QUERY_POOL)] for i in range(min(n, len(LINKEDIN_QUERY_POOL)))]


X_QUERIES = candidate.get('social_search.x') or ['("we\'re hiring" OR "we are hiring") (engineer OR developer) remote -filter:replies']
REDDIT_QUERIES = candidate.get('social_search.reddit') or ['hiring remote engineer']
SCROLLS = 3


class Checkpoint(Exception):
    """Raised the moment a platform shows a captcha/checkpoint/block page. The caller must stop, not retry."""


def _js_or_blank(browser, code, timeout=90):
    """For steps where one unanswered call should cost that step, not the whole source (a scroll, one job page)."""
    from mcp_browser import PageError  # needs the venv, so not at import time
    try:
        return browser.js(code, timeout=timeout)
    except PageError:
        return ''


def _guard(browser, platform):
    info = browser.js("(() => ({url: location.href, title: document.title, body: (document.body && document.body.innerText || '').slice(0, 3000)}))()")
    if not isinstance(info, dict):
        return
    if LOGIN_WALL[platform].search(info.get('url', '')):
        raise Checkpoint(f"{platform}: login wall at {info.get('url')}")
    if CHECKPOINT_MARKERS.search(info.get('title', '') + '\n' + info.get('body', '')):
        raise Checkpoint(f"{platform}: checkpoint/captcha page at {info.get('url')}")


def _scroll(browser, n=SCROLLS, pause=1.5):
    for _ in range(n):
        _js_or_blank(browser, '(() => { window.scrollBy(0, 2200); return true; })()')
        time.sleep(pause)


LINKEDIN_JS = r"""(async () => {
  // LinkedIn's 2026 search UI has hashed class names and no post URNs in the DOM. Each result is a DIV
  // with a `componentkey` attribute, introduced by a hidden "Feed post" label. Expand "... more" first
  // (a local display toggle, not an account action) so emails past the fold are in the text.
  for (const btn of [...document.querySelectorAll('button')].filter(x => /^\s*(…|\.\.\.)\s*more\s*$/i.test(x.innerText))) {
    try { btn.click(); } catch (e) {}
  }
  await new Promise(r => setTimeout(r, 800));
  const labels = [...document.querySelectorAll('h2, h3, span, div')].filter(e => e.childElementCount === 0 && e.textContent.trim() === 'Feed post');
  const seen = new Set(), out = [];
  for (const lab of labels) {
    let c = lab;
    for (let i = 0; i < 10 && c.parentElement; i++) { c = c.parentElement; if (c.hasAttribute('componentkey') && c.innerText.length > 150) break; }
    const key = c.getAttribute('componentkey') || c.innerText.slice(0, 120);
    if (seen.has(key)) continue; seen.add(key);
    const lines = c.innerText.split('\n').map(x => x.trim()).filter(Boolean);
    const timeIdx = lines.findIndex(x => /^\d+\s?(s|m|h|d|w|mo|yr)$/.test(x));
    const profile = ([...c.querySelectorAll('a[href*="/in/"], a[href*="/company/"]')][0] || {}).href || '';
    const mails = [...c.querySelectorAll('a[href^="mailto:"]')].map(a => a.getAttribute('href').slice(7));
    const degree = lines.findIndex(x => /^•\s*(1st|2nd|3rd\+?)$/.test(x));
    const headIdx = degree >= 0 ? degree + 1 : 2;
    const body = lines.slice(Math.max(timeIdx + 1, headIdx + 1)).filter(x => !/^(Follow|Like|Comment|Repost|Send|Feed post)$/.test(x));
    out.push({author: lines[1] || '', headline: lines[headIdx] || '', created: timeIdx >= 0 ? lines[timeIdx] : '',
              text: (body.join('\n') + (mails.length ? '\n' + mails.join(' ') : '')).slice(0, 4000), url: profile});
  }
  return out;
})()"""

X_JS = r"""(() => [...document.querySelectorAll('article')].map(a => {
  const t = a.querySelector('[data-testid=tweetText]');
  const time = a.querySelector('time');
  const name = (a.querySelector('[data-testid=User-Name]') || {}).innerText || '';
  return {author: name.split('\n')[0] || '', headline: name.split('\n')[1] || '',
          created: time ? time.getAttribute('datetime') : '',
          text: t ? t.innerText : '',
          url: time && time.closest('a') ? time.closest('a').href : ''};
}).filter(x => x.text))()"""

REDDIT_LIST_JS = r"""(() => [...document.querySelectorAll('.search-result-link')].map(r => {
  const a = r.querySelector('a.search-title');
  return {title: a ? a.innerText : '', href: a ? a.href : '',
          sub: (r.querySelector('.search-subreddit-link') || {}).innerText || '',
          created: ((r.querySelector('.search-time time') || {}).getAttribute ? r.querySelector('.search-time time').getAttribute('datetime') : '')};
}).filter(x => x.href))()"""


def fetch_linkedin(browser):
    out, seen = [], set()
    for q in linkedin_queries():
        url = ('https://www.linkedin.com/search/results/content/?keywords=' + quote(q) +
               '&datePosted=%22past-week%22&sortBy=%22date_posted%22')
        browser.navigate(url)
        time.sleep(4)
        _guard(browser, 'linkedin')
        _scroll(browser)
        for p in browser.js(LINKEDIN_JS) or []:
            if p.get('url') in seen:
                continue
            seen.add(p.get('url'))
            out.append(dict(source='linkedin', **p))
        time.sleep(3)
    return out


def fetch_x(browser):
    out, seen = [], set()
    since = (date.today() - timedelta(days=7)).isoformat()
    for q in X_QUERIES:
        url = 'https://x.com/search?q=' + quote(f'{q} since:{since}') + '&f=live'
        browser.navigate(url)
        time.sleep(5)
        _guard(browser, 'x')
        _scroll(browser)
        for p in browser.js(X_JS) or []:
            key = p.get('url') or p.get('text', '')[:80]
            if key in seen:
                continue
            seen.add(key)
            out.append(dict(source='x', **p))
        time.sleep(3)
    return out


# ---------- home feeds: good hiring posts often show up only in your own feed, never in search results.
# Your X "For you" and LinkedIn feed are already tuned to you. Scroll, collect after
# every scroll (X drops old articles from the DOM), keep only real hiring posts for engineers; triage does the rest.
FEED_HIRING = re.compile(r"\b(we('|’)?re hiring|we are hiring|i('|’)?m hiring|i am hiring|now hiring|hiring (a|an|for|our|\d+)|"
                         r"join (our|my) (founding )?team|looking for (a|an|our first) .{0,40}(engineer|developer)|open roles?|#hiring)\b", re.I)
FEED_ENG = re.compile(r'engineer|developer|\bsde\b|full[- ]?stack|back[- ]?end|front[- ]?end|\bai\b|\bml\b|llm|agent', re.I)


def _feed(browser, url, js, platform, scrolls=10):
    browser.navigate(url)
    time.sleep(5)
    _guard(browser, platform)
    got, seen = [], set()
    for i in range(scrolls):
        for p in browser.js(js) or []:
            key = p.get('url') or (p.get('text') or '')[:80]
            if key in seen:
                continue
            seen.add(key)
            t = p.get('text') or ''
            a = p.get('author') or ''
            if re.match(r'(Promoted|Sponsored)\b', a) or re.search(r'\bPromoted\b', t[:120]):
                continue  # ads
            if re.match(r'(Followed by|Suggested)\b', a) or re.search(r'\b(likes|loves|commented on|reposted|celebrates|supports|finds this)\b', a):
                p = dict(p, author='')  # a "X likes this" context line is not the poster; never greet it
            if FEED_HIRING.search(t) and FEED_ENG.search(t):
                got.append(dict(source=platform, **p))
        _js_or_blank(browser, '(() => { window.scrollBy(0, 1800); return 1; })()')
        time.sleep(2.5)
    return got


def fetch_x_home(browser):
    return _feed(browser, 'https://x.com/home', X_JS, 'x')


def fetch_linkedin_feed(browser):
    return _feed(browser, 'https://www.linkedin.com/feed/', LINKEDIN_JS, 'linkedin', scrolls=8)


def fetch_reddit(browser, max_posts=25):
    """old.reddit search lists the posts, then each post's own .json (same-origin fetch, the way a page
    load would) gives the full text. The site-wide search.json endpoint answers 403, item .json does not."""
    listing, seen = [], set()
    for q in REDDIT_QUERIES:
        browser.navigate('https://old.reddit.com/search?q=' + quote(q) + '&sort=new&t=week')
        time.sleep(3)
        _guard(browser, 'reddit')
        for r in browser.js(REDDIT_LIST_JS) or []:
            title = r.get('title', '')
            if r['href'] in seen or re.search(r'for hire|hire me|looking for (work|job)|\[for hire\]', title, re.I):
                continue
            seen.add(r['href'])
            listing.append(r)
        time.sleep(2)
    out = []
    for r in listing[:max_posts]:
        path = re.sub(r'^https?://[^/]+', '', r['href']).split('?')[0].rstrip('/')
        data = browser.js("(async () => { const res = await fetch('" + path + "/.json?raw_json=1', {credentials: 'include'});"
                          " if (!res.ok) return {err: res.status}; const j = await res.json(); const d = j[0].data.children[0].data;"
                          " return {author: d.author, text: (d.title || '') + '\\n' + (d.selftext || ''), created: new Date(d.created_utc * 1000).toISOString()}; })()")
        if not isinstance(data, dict) or data.get('err'):
            continue
        out.append(dict(source='reddit', author=data.get('author', ''), headline=r.get('sub', ''),
                        created=data.get('created', ''), text=data.get('text', '')[:4000], url=r['href']))
        time.sleep(1.2)
    return out


# ---------- LinkedIn Jobs, in your real Chrome (logged in) ----------
# Job lists and descriptions: same-origin fetches from a linkedin.com tab (the light HTML endpoints LinkedIn's
# own job pages use), parsed in the page. Company: its About page is opened once (cached for good) for the
# website and company size, so big employers are skipped and the email finder gets the real domain.
LI_JOB_QUERIES = ['AI engineer', 'generative AI engineer', 'LLM engineer', 'AI agent developer', 'machine learning engineer',
                  'full stack developer', 'full stack engineer', 'backend developer', 'backend engineer', 'python developer',
                  'node.js developer', 'software engineer', 'software developer', 'SDE', 'founding engineer', 'react developer',
                  'next.js developer', 'typescript developer', 'django developer', 'MERN stack developer']
# (LinkedIn location, workplace filter f_WT: 1 on-site, 2 remote, 3 hybrid, label) per dashboard location setting,
# from profile.json "search_locations"
LI_SEARCHES = {k: (v.get('linkedin_location') or candidate.COUNTRY, '2' if k == 'remote' else '1%2C3',
                   f"Remote ({v.get('linkedin_location') or candidate.COUNTRY})" if k == 'remote' else f"{v.get('label', k)} (on-site/hybrid)")
               for k, v in (candidate.get('search_locations', {}) or {}).items()}
_STATE = os.environ.get('AUTOPILOT_STATE') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'state')
LI_COMPANIES = os.path.join(_STATE, 'li_companies.json')
LI_JOBS_SEEN = os.path.join(_STATE, 'li_jobs.json')
# Returned as raw HTML and parsed in Python: on linkedin.com, DOMParser yields an empty document (Trusted Types).
LI_FETCH_JS = """(async () => { const r = await fetch(URL, {credentials: 'include'}); if (!r.ok) return 'ERR ' + r.status;
  const t = await r.text(); const i = t.indexOf(START); return i < 0 ? t.slice(0, LIMIT) : t.slice(i, i + LIMIT); })()"""
LI_CARD = re.compile(r'data-entity-urn="urn:li:jobPosting:(\d+)".*?base-search-card__title">\s*(.*?)\s*</h3>.*?'
                     r'base-search-card__subtitle">(.*?)</h4>.*?job-search-card__location">\s*(.*?)\s*</span>(.*?)</li>', re.S)


def _li_fetch(browser, url, start='', limit=60000):
    code = LI_FETCH_JS.replace('URL', json.dumps(url)).replace('START', json.dumps(start)).replace('LIMIT', str(limit))
    r = _js_or_blank(browser, code, timeout=60)
    r = r if isinstance(r, str) else ''
    if r.startswith('ERR '):
        code = int(r[4:] or 0)
        if code in (429, 999):
            raise Checkpoint(f'linkedin_jobs: HTTP {code} (rate limited)')
        return ''
    return r


LI_DETAIL_JS = """(async () => { const r = await fetch(URL, {credentials: 'include'}); if (!r.ok) return 'ERR ' + r.status;
  const t = await r.text(); const i = t.indexOf('message-the-recruiter'), j = t.indexOf('show-more-less-html__markup');
  return (i >= 0 ? t.slice(i, i + 2500) : '') + '<!--SPLIT-->' + (j >= 0 ? t.slice(j, j + 20000) : ''); })()"""


def _li_job_detail(browser, jid):
    """The job's description plus LinkedIn's "Direct message the job poster" block when the poster is public."""
    r = _js_or_blank(browser, LI_DETAIL_JS.replace('URL', json.dumps(f'/jobs-guest/jobs/api/jobPosting/{jid}')), timeout=60)
    r = r if isinstance(r, str) else ''
    if r.startswith('ERR '):
        if r[4:].strip() in ('429', '999'):
            raise Checkpoint(f'linkedin_jobs: HTTP {r[4:]} (rate limited)')
        return ''
    return r


def _li_poster(body):
    """{name, url} of the person who posted the job (a real hiring manager or in-house recruiter), or None."""
    seg = body.split('<!--SPLIT-->')[0]
    href = re.search(r'href="(https://[a-z]+\.linkedin\.com/in/[^"?]+)', seg)
    name = re.search(r'base-main-card__title[^>]*>\s*(.*?)\s*<', seg, re.S)
    if not href:
        return None
    return dict(name=_clean(name.group(1)) if name else '', url='https://www.linkedin.com/in/' + href.group(1).rstrip('/').split('/in/')[1] + '/')


def _clean(h):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', h or ''))).strip()


def _load(path):
    try:
        return json.load(open(path))
    except Exception:
        return {}


def _dump(path, obj):
    json.dump(obj, open(path + '.tmp', 'w'))
    os.replace(path + '.tmp', path)


def _li_company(browser, url, companies):
    slug = (re.search(r'/company/([^/?#]+)', url or '') or [None, ''])[1]
    if not slug:
        return {}
    if slug in companies:
        return companies[slug]
    browser.navigate(f'https://www.linkedin.com/company/{slug}/about/')
    time.sleep(4)
    _guard(browser, 'linkedin_jobs')
    t = ''
    for _ in range(3):  # the SPA fills the About section a moment after load
        t = browser.js("(() => (document.querySelector('main') || document.body).innerText.slice(0, 8000))()") or ''
        if 'Company size' in t or 'Website' in t:
            break
        time.sleep(2)
    web = (re.search(r'\nWebsite\s*\n\s*(\S+)', t) or [None, ''])[1]
    size = (re.search(r'\nCompany size\s*\n\s*([^\n]+)', t) or [None, ''])[1]
    companies[slug] = info = dict(website=web, size=size, at=time.strftime('%Y-%m-%d'))
    time.sleep(2)
    return info


def _big(size):
    """'1,001-5,000 employees' -> True. Unknown size counts as small."""
    m = re.match(r'([\d,]+)', size or '')
    return bool(m) and int(m.group(1).replace(',', '')) > 500


def fetch_linkedin_jobs(browser, pages=2, max_new_jobs=120, max_new_companies=50):
    from fetch_boards import BIGCO, BIGCO_TEXT, ENG_TITLE, MARKETPLACE, MARKETPLACE_TEXT, ONSITE_TEXT, POOL_TITLE
    companies, seen = _load(LI_COMPANIES), _load(LI_JOBS_SEEN)
    cutoff = (date.today() - timedelta(days=21)).isoformat()
    seen = {k: v for k, v in seen.items() if v.get('at', '9') >= cutoff}
    browser.navigate('https://www.linkedin.com/jobs/')
    time.sleep(3)
    _guard(browser, 'linkedin_jobs')
    import settings as cfg
    s = cfg.load()
    searches = [LI_SEARCHES[k] for k in (list(LI_SEARCHES) if s['any_location'] else s['locations']) if k in LI_SEARCHES]
    import roles
    cards = {}
    for loc, wt, label in searches:
        for q, searched_as in roles.queries(s):  # dashboard "Roles" + "Apply as"
            for page in range(pages):
                url = (f'/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords={quote(q)}&location={quote(loc)}&f_WT={wt}'
                       f'&f_TPR=r86400{roles.li_filter(searched_as)}&start={page * 10}')
                got = LI_CARD.findall(_li_fetch(browser, url))
                for jid, title, sub, where, rest in got:
                    cu = (re.search(r'href="([^"]*/company/[^"?]+)', sub) or [None, ''])[1]
                    dt = (re.search(r'datetime="([^"]+)"', rest) or [None, ''])[1]
                    cards.setdefault(jid, dict(id=jid, title=_clean(title), company=_clean(sub), company_url=cu,
                                               where=_clean(where), date=dt, label=label, remote=(wt == '2'), searched_as=searched_as))
                time.sleep(2)
                if len(got) < 10:
                    break
    out, new_jobs, new_cos = [], 0, 0
    for jid, c in cards.items():
        title, company = c.get('title', ''), c.get('company', '')
        if jid in seen:
            if seen[jid].get('post'):
                out.append(seen[jid]['post'])
            continue
        if BIGCO.search(company) or MARKETPLACE.search(company) or POOL_TITLE.search(title) or not ENG_TITLE.search(title):
            seen[jid] = dict(at=time.strftime('%Y-%m-%d'), skip='big company, marketplace or not engineering', title=title[:80], company=company[:60])
            continue
        if new_jobs >= max_new_jobs:
            continue
        slug = (re.search(r'/company/([^/?#]+)', c.get('company_url') or '') or [None, ''])[1]
        if slug and slug not in companies and new_cos >= max_new_companies:
            continue  # look this company up next run
        if slug and slug not in companies:
            new_cos += 1
        try:
            co = _li_company(browser, c.get('company_url'), companies)
        except Checkpoint:
            raise
        except Exception:
            co = {}
        if _big(co.get('size')):
            seen[jid] = dict(at=time.strftime('%Y-%m-%d'), skip=f"company size {co.get('size')}")
            continue
        body = _li_job_detail(browser, jid)
        new_jobs += 1
        time.sleep(2)
        if not body:
            continue
        m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', body, re.S)
        desc = _clean(re.sub(r'<(br|/p|/li)[^>]*>', ' ', m.group(1))) if m else ''
        crit = {_clean(h): _clean(v) for h, v in re.findall(r'description__job-criteria-subheader">(.*?)</h3>\s*<span[^>]*>(.*?)</span>', body, re.S)}
        d = dict(links=[html.unescape(u) for u in re.findall(r'href="(https?://[^"]+)"', m.group(1) if m else '')])
        skip = ('large company' if BIGCO_TEXT.search(desc) or re.search(r'\b(limited|ltd)\)', desc[:600], re.I) else
                'talent marketplace' if MARKETPLACE_TEXT.search(desc) else
                'hybrid or office' if c.get('remote', True) and ONSITE_TEXT.search(desc) and not re.search(r'fully remote|100% remote|remote[- ]first', desc, re.I) else '')
        links = [u for u in (d.get('links') or []) if 'linkedin.com' not in u][:3]
        web = co.get('website') or ''
        text = (f"{company} | {title} | {c.get('label', 'Remote')} | {c.get('where', '')} | {crit.get('Seniority level', '')} | "
                f"{crit.get('Employment type', '')} | {co.get('size', '')}\n{desc[:3500]}\n" + ' '.join(([web] if web else []) + links))
        post = dict(source='linkedin_jobs', author=company, headline='', company=company, title=title,
                    created=c.get('date') or time.strftime('%Y-%m-%d'), text=text, url=f'https://www.linkedin.com/jobs/view/{jid}/',
                    level=roles.job_level(title, desc, crit.get('Seniority level', ''), c.get('searched_as', '')),
                    poster=_li_poster(body))
        seen[jid] = dict(at=time.strftime('%Y-%m-%d'), skip=skip, post=None if skip else post)
        if not skip:
            out.append(post)
    _dump(LI_COMPANIES, companies)
    _dump(LI_JOBS_SEEN, seen)
    return out


FETCHERS = dict(linkedin=fetch_linkedin, linkedin_jobs=fetch_linkedin_jobs, x=fetch_x, reddit=fetch_reddit,
                x_home=fetch_x_home, linkedin_feed=fetch_linkedin_feed)


if __name__ == '__main__':
    # Manual test: python social_sources.py linkedin|x|reddit  -> prints counts + posts that contain an email
    import json, sys
    from mcp_browser import Browser
    platforms = sys.argv[1:] or ['linkedin', 'x', 'reddit']
    email_re = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
    with Browser() as b:
        for pl in platforms:
            try:
                posts = FETCHERS[pl](b)
            except Checkpoint as e:
                print(f'{pl}: STOPPED {e}')
                continue
            with_email = [p for p in posts if email_re.search(p['text'])]
            print(f'{pl}: {len(posts)} posts, {len(with_email)} with an email')
            json.dump(posts, open(f'/tmp/social_{pl}.json', 'w'), indent=1, ensure_ascii=False)
