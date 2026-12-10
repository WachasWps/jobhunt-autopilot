#!/usr/bin/env python3
"""Remote job boards with a free public API (no login, no browser). Currently Himalayas, which labels
every job with the countries allowed to apply and their time zones, so "remote and open to India" is a
fact from the board, not a guess from post text.

Kept: India in the allowed countries (or no restriction) AND IST (+5.5) among the time zones; Entry or
Mid level; posted in the last 14 days; not a contract-labour marketplace (Mercor, micro1 and the like
are not employers you can cold email). Returned in the same post shape as the other sources, plus
`company` so the email finder can locate the company's own website.

    python3 fetch_boards.py        # prints counts and a few samples
"""
import html, json, os, re, time, urllib.request
from email.utils import parsedate_to_datetime
from urllib.parse import quote

QUERIES = ['ai engineer', 'llm engineer', 'agent', 'generative ai', 'rag', 'voice ai', 'chatbot', 'automation engineer', 'full stack',
           'backend engineer', 'software engineer', 'product engineer', 'founding engineer', 'python developer', 'django', 'fastapi',
           'node', 'typescript', 'react', 'next.js']
MAX_PAGES = 4  # results are newest first, 20 a page; stop paging once a page reaches past MAX_AGE_DAYS
MARKETPLACE = re.compile(r'mercor|micro1|askable|pavago|toptal|turing|outlier|remotasks|braintrust|andela|crossover|a\.team|'
                         r'scale ai|invisible tech|alignerr|data ?annotation|consult|staffing|recruit|talent|outsourc|freelanc|hiring ?partner|g2i|ishir|'
                         r'binance|atlassian|tether|major league hacking|deel|upwork|fiverr', re.I)  # + big cos: no founder inbox to cold email
POOL_TITLE = re.compile(r'talent pool|talent network|general application|future opportunities|evaluation expert|annotat|ai trainer', re.I)
MAX_AGE_DAYS = 21
STATE = os.environ.get('AUTOPILOT_STATE') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'state')
# Large employers and IT-services firms: there is no founder inbox, and a careers@ there is a black hole.
BIGCO = re.compile(r'\b(infosys|tcs|tata|wipro|hcl|tech mahindra|cognizant|accenture|capgemini|ibm|deloitte|ey|pwc|kpmg|ust|zensar|ltimindtree|'
                   r'mphasis|persistent|hexaware|birlasoft|coforge|cyient|genpact|virtusa|nagarro|globallogic|epam|thoughtworks|'
                   r'amazon|google|microsoft|meta|oracle|sap|salesforce|adobe|cisco|intel|nvidia|qualcomm|samsung|ups|fedex|walmart|'
                   r'jpmorgan|goldman|morgan stanley|citi|hsbc|barclays|deutsche|wells fargo|american express|visa|mastercard|paypal|'
                   r'regeneron|lonza|novartis|pfizer|siemens|bosch|philips|honeywell|ge|unilever|nestle|reliance|flipkart|paytm|'
                   r'pubmatic|simform|flexiple|uplers|turing|toptal|crossover|mercor|lemon\.io|arc\.dev|braintrust|andela|'
                   r'randstad|adecco|manpower|teamlease|quess|xpheno|michael page|hays|robert half|bristol myers|sanmina|ericsson|'
                   r'apple|puma|vestas|kaplan|celanese|fis|reply|expleo|nokia|dell|hp|lenovo|atlassian|binance|tether|gitlab|'
                   r'zoominfo|doximity|stockx|oportun|jumio|salesloft|swiggy|zomato|ola|uber|razorpay|phonepe|myntra|byju|ixigo|nykaa|'
                   r'policybazaar|zepto|meesho|cred|groww|zerodha|freshworks|zoho|optum|conduent|applied materials)\b', re.I)
BIGCO_TEXT = re.compile(r'fortune (500|100|1000)|\b\d{1,3}(,\d{3})+\+? (employees|people|colleagues|team members)|'
                        r'\b\d{2,3}\+? (countries|offices)\b|global leader|world.?s (largest|leading)|\bnyse\b|\bnasdaq\b|'
                        r'publicly (traded|listed)|listed on the|multinational', re.I)
MARKETPLACE_TEXT = re.compile(r'\b(micro1|mercor|turing\.com|toptal|crossover|outlier\.ai|braintrust|andela|uplers|flexiple|alignerr)\b', re.I)
ENG_TITLE = re.compile(r'engineer|developer|programmer|full[- ]?stack|back[- ]?end|front[- ]?end|software|\bsde\b|\bai\b|\bml\b|llm|architect', re.I)
ONSITE_TEXT = re.compile(r'\b(hybrid|work from office|wfo|in[- ]office|on[- ]?site|onsite)\b', re.I)


def _get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def _text(h):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', h or ''))).strip()


def _pages(q, cutoff):
    for page in range(1, MAX_PAGES + 1):
        try:
            jobs = _get(f'https://himalayas.app/jobs/api/search?q={quote(q)}&country=IN&limit=20&page={page}').get('jobs', [])
        except Exception:
            return
        yield from jobs
        time.sleep(1)
        if len(jobs) < 20 or min((j.get('pubDate') or 0) for j in jobs) < cutoff:
            return


def fetch_himalayas(queries=QUERIES):
    out, seen = [], set()
    cutoff = time.time() - MAX_AGE_DAYS * 86400
    for q in queries:
        for j in _pages(q, cutoff):
            key = j.get('guid') or j.get('applicationLink')
            if key in seen:
                continue
            seen.add(key)
            locs, tzs = j.get('locationRestrictions') or [], j.get('timezoneRestrictions') or []
            level = ' '.join(j.get('seniority') or [])
            if (locs and 'India' not in locs) or (tzs and 5.5 not in tzs):
                continue
            if (j.get('pubDate') or 0) < cutoff or MARKETPLACE.search(j.get('companyName') or '') or BIGCO.search(j.get('companyName') or '') or POOL_TITLE.search(j.get('title') or ''):
                continue
            if level and not re.search(r'entry|mid', level, re.I):
                continue
            where = 'India' if locs == ['India'] else ('worldwide' if not locs else f'{len(locs)} countries incl. India')
            links = [u for u in re.findall(r'href="(https?://[^"]+)"', j.get('description') or '') if 'himalayas.app' not in u][:4]
            text = (f"{j.get('companyName')} | {j.get('title')} | Remote ({where}, IST) | {level} | {j.get('employmentType') or ''}\n"
                    f"{_text(j.get('description'))[:3500]}" + ('\n' + ' '.join(links) if links else ''))
            out.append(dict(source='himalayas', author=j.get('companyName') or '', headline='', company=j.get('companyName') or '', title=j.get('title') or '',
                            created=time.strftime('%Y-%m-%d', time.localtime(j.get('pubDate') or 0)), text=text,
                            url=j.get('applicationLink') or ''))
    return out


UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36',
      'Accept-Language': 'en'}


def _html(url, timeout=25):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def _cache(name):
    path = os.path.join(STATE, f'board_cache_{name}.json')
    try:
        c = json.load(open(path))
    except Exception:
        c = {}
    cutoff = time.strftime('%Y-%m-%d', time.localtime(time.time() - MAX_AGE_DAYS * 86400))
    return path, {k: v for k, v in c.items() if (v.get('created') or '9') >= cutoff}


def _save(path, c):
    os.makedirs(STATE, exist_ok=True)
    json.dump(c, open(path + '.tmp', 'w'))
    os.replace(path + '.tmp', path)


# ---------- We Work Remotely (RSS; region field) ----------
WWR_CATS = ['remote-full-stack-programming-jobs', 'remote-back-end-programming-jobs', 'remote-front-end-programming-jobs', 'remote-programming-jobs']


def fetch_wwr():
    out, seen = [], set()
    cutoff = time.time() - MAX_AGE_DAYS * 86400
    for cat in WWR_CATS:
        try:
            b = _html(f'https://weworkremotely.com/categories/{cat}.rss')
        except Exception:
            continue
        for it in re.findall(r'<item>(.*?)</item>', b, re.S):
            f = lambda tag: html.unescape((re.search(f'<{tag}>(.*?)</{tag}>', it, re.S) or [None, ''])[1]).strip()
            link, region, title = f('link') or f('guid'), f('region'), f('title')
            if link in seen:
                continue
            seen.add(link)
            try:
                ts = parsedate_to_datetime(f('pubDate')).timestamp()
            except Exception:
                continue
            if ts < cutoff or not re.search(r'anywhere|worldwide|asia|india|apac', region, re.I):
                continue
            company, _, role = title.partition(':')
            if BIGCO.search(company) or MARKETPLACE.search(company) or POOL_TITLE.search(role) or not ENG_TITLE.search(role):
                continue
            if BIGCO_TEXT.search(_text(html.unescape(f('description')))) or MARKETPLACE_TEXT.search(_text(html.unescape(f('description')))):
                continue
            desc_html = html.unescape(f('description'))
            links = [u for u in re.findall(r'href="(https?://[^"]+)"', desc_html) if 'weworkremotely' not in u][:4]
            # header carries no worldwide word on purpose: WWR's "Anywhere in the World" tag is often wrong
            # (US companies use it), so the description itself must not name another country (judge.location_match)
            text = (f"{company.strip()} | {role.strip()} | Remote | {f('type')}\n{_text(desc_html)[:3500]}"
                    + ('\n' + ' '.join(links) if links else ''))
            out.append(dict(source='wwr', author=company.strip(), headline='', company=company.strip(), title=role.strip(),
                            created=time.strftime('%Y-%m-%d', time.localtime(ts)), text=text, url=link))
        time.sleep(1)
    return out


if __name__ == '__main__':
    import sys
    which = sys.argv[1] if len(sys.argv) > 1 else 'himalayas'
    posts = dict(himalayas=fetch_himalayas, wwr=fetch_wwr)[which]()
    print(len(posts), which, 'posts')
    for p in posts[:20]:
        print('-', p['company'][:28], '|', p['text'].split('\n')[0][:120])
