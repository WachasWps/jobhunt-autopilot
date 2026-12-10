#!/usr/bin/env python3
"""Shared judgment/drafting logic for the local-model pipelines (HN via draft_local.py, LinkedIn/X/Reddit
via draft_social.py), so the two can't drift apart on the rules.

What a small local model is trusted with, and what it isn't (from testing): it follows STYLE rules well
(no dashes, casual voice, refuses to fabricate). Its FIT and ELIGIBILITY calls are not reliable alone: it
passed roles needing years of a stack the candidate never used, "remote" posts that were US-citizenship-only,
and a freelancer's own availability post. So everything that can be decided by
plain rules is decided here in code before the model sees a post: location (from the dashboard
settings), seniority, recruiter/aggregator/self-listing filters, "the email must literally be in the
post", and "never judge the same post twice". The model only decides domain fit and writes the email.
"""
import hashlib, json, os, re, sys, time
from datetime import date

import candidate
import settings as cfg

OUT = None  # set by the importing script
STATE = cfg.STATE_DIR
SEEN_PATH = os.path.join(STATE, 'seen_posts.json')
RUNS_PATH = os.path.join(STATE, 'runs.jsonl')
LEADS_NO_EMAIL = os.path.join(STATE, 'leads_no_email.json')

FACTS = candidate.get('llm_facts', '')

FILTER_SCHEMA = dict(type='object', properties=dict(
    domain=dict(type='string', enum=candidate.domain_keys() + ['other']),
    worth_drafting=dict(type='boolean'),
    reason=dict(type='string'),
    company=dict(type='string'),
    role=dict(type='string'),
), required=['domain', 'worth_drafting', 'reason', 'company', 'role'], additionalProperties=False)

EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')
# Remote posts must not be locked to another country. Default-deny: a post that names a country/US city
# needs an explicit worldwide/India signal to pass. ("remote-first" is a culture claim, not a location.)
WORLDWIDE_OK = re.compile(r'worldwide|any ?time ?zone|\bglobal(ly)?\b|\bindia\b|anywhere|\bIST\b|apac', re.I)
COUNTRY_NAMED = re.compile(
    r'remote\s*\((?!.*(worldwide|global|anywhere|india))[a-z ,/&]+\)|\b(us|u\.s\.|usa|uk|canada|emea|europe|eu|latam)[- ]?(only|based|remote)\b|'
    r'citizen(s|ship)?\b|clearable|clearance|green card|work authori[sz]ation in the|east coast|west coast|\b(est|pst|cst|edt|pdt|et|pt) (hours|overlap|time ?zone)|'
    r'us (hours|time ?zones?|based)|\((?:us|uk|usa|eu|emea|canada|europe)(?:[ ,/&]+(?:or |and )?(?:us|uk|usa|eu|emea|canada|europe))*\)|'
    r'remote\s*[-:,(]\s*(?:us|uk|eu|europe|usa|canada|americas|emea|latam|north america)\b|'
    r'\blos angeles\b|\bnew york\b|\bsan francisco\b|\bunited states\b|\bethiopians?\b|\bphilippines\b|'
    r'\b(london|berlin|paris|amsterdam|munich|dublin|stockholm|zurich|lisbon|madrid|barcelona|toronto|vancouver|montreal|sydney|melbourne|'
    r'singapore|dubai|tel aviv|seattle|boston|austin|chicago|denver|miami|atlanta|bay area|cologne|hamburg|frankfurt|'
    r'germany|france|netherlands|spain|portugal|italy|sweden|norway|denmark|finland|switzerland|austria|belgium|ireland|israel|'
    r'australia|new zealand|japan|korea|united kingdom|england|scotland)\b', re.I)
# 4+ years is out; 3+ / 3-5 asks are in (with ~2 years, applying to 3+ asks gets replies; 4+ rarely does)
SENIOR = re.compile(r'\b([4-9]|1[0-9])\s*\+\s*(yrs|years)|\b([4-9]|1[0-9])\s*(-|to)\s*\d+\s*(yrs|years)|senior staff|principal engineer|\bstaff engineer\b|head of engineering|\bvp\b', re.I)
SENIOR_TITLE = re.compile(r'\bsenior\b|\bcto\b|chief technology|technical lead|tech lead|\bsr\b\.?|\bstaff\b|\blead (software|engineer|developer|backend|full|ai)', re.I)
JUNIOR_OK = re.compile(r'\bjunior\b|\bmid[- ]?(level|senior)?\b|\bassociate\b|new grads?|entry[- ]level|\b[0-2]\s*\+\s*(yrs|years)|\b[0-2]\s*(-|to)\s*[2-4]\s*(yrs|years)|sde[- ]?(1|i|2|ii)\b|engineer (i|ii|1|2)\b', re.I)
SELF_LISTING = re.compile(r'willing to relocate|r.?sum.?/cv|fractional cto|available for (hire|contract|work)|'
                           r'\bi am a\b.{0,30}(developer|engineer)|open to (work|contract|freelance)|#opentowork|hire me', re.I)
RECRUITER_HEADLINE = re.compile(r'recruit|talent|\bhr\b|human resource|staffing|consultan|placement|headhunt|sourcer|acquisition|'
                                 r'hiring partner|people prime|job ?board|careers? (at|page)', re.I)
AGGREGATOR_AUTHOR = re.compile(r'jobs\b|remote ?(woo|yeah|ok|rocket)|freelanly|hidden jobs|allweb3|hiring ?(daily|alerts)|job ?alerts|careers\b', re.I)
FREEMAIL = {'gmail.com', 'googlemail.com', 'yahoo.com', 'yahoo.in', 'outlook.com', 'hotmail.com', 'live.com', 'icloud.com',
            'proton.me', 'protonmail.com', 'rediffmail.com', 'aol.com', 'zoho.com'}
OWNER_HEADLINE = re.compile(r'found|\bceo\b|\bcto\b|\bcoo\b|owner|building|chief|head of|director|\bvp\b|engineering manager|hiring manager|partner at', re.I)
UNPAID = re.compile(r'\bunpaid\b|(cash|salary|pay|compensation)\W+(\w+\W+){0,3}(upon|after|post|once we (close|raise))\W+(\w+\W+){0,2}(financing|funding|raise|round)|deferred (salary|pay|compensation)|equity[- ]only|equity[- ]first|pre-funding|sweat equity|no salary|stipend|\binternship\b|\bintern\b', re.I)
REMOTE = re.compile(r'\bremote\b|work from (home|anywhere)|\bwfh\b', re.I)
# "No remote, hybrid or work-from-home" contains the word remote; a negated mention must not count as remote.
NOT_REMOTE = re.compile(r'\bpart(ly|ially|[- ]time)?\s+remote|\bon[- ]?site\s*\((part|partial|some)|\bno\s+(remote|wfh|work[- ]from[- ]home)|not\s+(a\s+)?remote|(strictly|only)\s+(in[- ]house|on[- ]?site|in[- ]office)|remote\s+(is\s+)?not\s+(possible|available|an option)', re.I)
# A remote post that names other countries as the hiring location (and not India) is not for you.
OTHER_COUNTRY = re.compile(r'\b(pakistan|vietnam|nigeria|bangladesh|egypt|kenya|brazil|mexico|argentina|colombia|latam|latin america|'
                           r'africa|ukraine|poland|romania|turkey|indonesia|philippines|ethiopia|ghana|south africa)\b', re.I)
# Needing US-hours overlap rules a post out even when it also says India (EventMobi: "open to India ... work in EST time zones").
US_HOURS = re.compile(r'\b(work|available|overlap|aligned?|support)\w*\b.{0,40}\b(est|edt|pst|pdt|cst|cdt|et|pt|eastern|pacific|central|us|north american?)'
                      r'\s+(time\s?zones?|hours|business hours|working hours)|\b(est|pst|et|pt|us)\s+(time\s?zones?|hours)\s+(required|mandatory|overlap)', re.I)
LOW_RATE = re.compile(r'\$\s?(\d{1,2})(\.\d+)?\s?(usd)?\s?(/|per|an)\s?(hr|hour)', re.I)


NOT_HIRING_INBOX = re.compile(r'^(support|help|privacy|legal|security|abuse|billing|sales|noreply|no-reply|donotreply|accommodations?|'
                              r'accessibility|press|media|marketing|unsubscribe|dpo|gdpr|compliance)\b', re.I)


def extract_email(text):
    for m in EMAIL_RE.finditer(text or ''):
        e = m.group(0).strip('.')
        if re.search(r'\.(png|jpe?g|gif|webp|svg)$', e, re.I) or 'example.' in e or NOT_HIRING_INBOX.search(e):
            continue
        if re.search(r'@(micro1|mercor|turing|toptal|crossover|outlier|braintrust|andela|uplers|flexiple)\.', e, re.I):
            continue
        return e
    return ''


def location_match(text, s):
    """Return 'remote', a city key, or '' if the post's location isn't one you selected on the dashboard."""
    other = OTHER_COUNTRY.search(text) and not re.search(r'\bindia\b', text, re.I)
    if US_HOURS.search(text):
        return ''
    if REMOTE.search(text) and not NOT_REMOTE.search(text) and not other and not (COUNTRY_NAMED.search(text) and not WORLDWIDE_OK.search(text)):
        if s['any_location'] or 'remote' in s['locations']:
            return 'remote'
    for key in cfg.CITIES:
        if (s['any_location'] or key in s['locations']) and cfg.city_regex(key).search(text):
            return key
    return ''


def location_line(match):
    return candidate.location_line(match, cfg.CITIES)


def post_key(p):
    return hashlib.sha1(f"{p.get('source')}|{p.get('author')}|{(p.get('text') or '')[:400]}".encode()).hexdigest()[:16]


def load_seen():
    try:
        return json.load(open(SEEN_PATH))
    except Exception:
        return {}


def save_seen(seen):
    os.makedirs(STATE, exist_ok=True)
    json.dump(seen, open(SEEN_PATH + '.tmp', 'w'))
    os.replace(SEEN_PATH + '.tmp', SEEN_PATH)


def triage(posts, index, lookup_fn, domain_fn, s, seen, find_fn=None, find_budget=12):
    """Rule-based filtering. Returns (candidates, counts). Candidates carry p['match'] and p['email'].
    A post with no email goes to find_fn (finder.find_email: the address the company publishes on its own
    site or job page), at most find_budget lookups per run; the rest wait for the next run. Posts with no
    email anywhere are kept as DM-only leads for the dashboard."""
    shash = cfg.settings_hash(s)
    counts = dict(posts=len(posts), seen_before=0, location=0, senior=0, recruiter=0, self_listing=0, unpaid=0,
                  no_email=0, already_contacted=0, candidates=0, finder_tried=0, finder_found=0)
    out, no_email, emails, dm_leads = [], [], set(), []
    found_map = _prefetch_emails(posts, seen, shash, s, find_fn, find_budget) if find_fn else {}
    for p in posts:
        text = p.get('text') or ''
        k = post_key(p)
        prev = seen.get(k)
        retry = find_fn and prev and prev.get('verdict') == 'no_email'  # judged before the finder existed
        if prev and not retry and (prev.get('verdict') in ('drafted', 'contacted') or prev.get('shash') == shash):
            counts['seen_before'] += 1
            continue
        verdict = _rule_verdict(p, s)
        if verdict:
            counts[verdict] += 1
            seen[k] = dict(verdict=verdict, shash=shash, at=time.strftime('%Y-%m-%d %H:%M'), source=p.get('source'))
            continue
        email, found_on, searched = extract_email(text), '', False
        if not email and k in found_map:
            counts['finder_tried'] += 1
            searched = True
            f = found_map[k]
            if f:
                email, found_on = f['email'], f['found_on']
                counts['finder_found'] += 1
        if not email:
            counts['no_email'] += 1
            seen[k] = dict(verdict='no_email_searched' if searched else 'no_email', shash=shash, at=time.strftime('%Y-%m-%d %H:%M'), source=p.get('source'))
            no_email.append(dict(source=p.get('source'), author=p.get('author', ''), headline=p.get('headline', ''),
                                 text=text[:500], url=p.get('url', ''), match=location_match(text, s),
                                 seen_at=time.strftime('%Y-%m-%d %H:%M')))
            if p.get('poster'):
                dm_leads.append(_dm_lead(p, location_match(text, s), 'no email found'))
            continue
        free = email.split('@')[-1].lower() in FREEMAIL
        if free and not OWNER_HEADLINE.search((p.get('headline') or '') + ' ' + (p.get('author') or '')) and p.get('source') != 'hn':
            counts['recruiter'] += 1  # personal gmail from someone who doesn't own the company: a job reposter
            seen[k] = dict(verdict='recruiter', shash=shash, at=time.strftime('%Y-%m-%d %H:%M'), source=p.get('source'))
            continue
        if lookup_fn(email, index) or lookup_fn(domain_fn(email), index):
            counts['already_contacted'] += 1
            seen[k] = dict(verdict='contacted', shash=shash, at=time.strftime('%Y-%m-%d %H:%M'), source=p.get('source'))
            continue
        if email.lower() in emails:  # same job listed twice on a board
            counts['already_contacted'] += 1
            continue
        emails.add(email.lower())
        out.append(dict(p, key=k, match=location_match(text, s), email=email, email_found_on=found_on))
        if p.get('poster') and GENERIC_INBOX.match(email):
            dm_leads.append(_dm_lead(p, location_match(text, s), f'only a generic inbox ({email})'))
    counts['candidates'] = len(out)
    counts['dm_leads'] = len(dm_leads)
    _save_no_email(no_email)
    _save_dm_leads(dm_leads)
    return out, counts


def _rule_verdict(p, s):
    text = p.get('text') or ''
    if RECRUITER_HEADLINE.search(p.get('headline') or '') or AGGREGATOR_AUTHOR.search(p.get('author') or ''):
        return 'recruiter'
    if SELF_LISTING.search(text):
        return 'self_listing'
    if not location_match(text, s):
        return 'location'
    if SENIOR.search(text) or (SENIOR_TITLE.search(text[:400]) and not JUNIOR_OK.search(text)):
        return 'senior'
    if UNPAID.search(text) or any(int(m.group(1)) < 25 for m in LOW_RATE.finditer(text)):
        return 'unpaid'
    return None


def _prefetch_emails(posts, seen, shash, s, find_fn, budget, workers=8):
    """Run the (slow, network-bound) email finder for up to `budget` no-email survivors in parallel."""
    from concurrent.futures import ThreadPoolExecutor
    todo = []
    for p in posts:
        k = post_key(p)
        prev = seen.get(k)
        retry = prev and prev.get('verdict') == 'no_email'
        if prev and not retry and (prev.get('verdict') in ('drafted', 'contacted') or prev.get('shash') == shash):
            continue
        if extract_email(p.get('text') or '') or _rule_verdict(p, s):
            continue
        todo.append((k, p))
        if len(todo) >= budget:
            break

    def one(kp):
        try:
            return kp[0], find_fn(kp[1])
        except Exception:
            return kp[0], None
    with ThreadPoolExecutor(workers) as ex:
        return dict(ex.map(one, todo))


GENERIC_INBOX = re.compile(r'(info|hello|hi|contact|careers?|jobs?|hr|team|support|admin|recruit\w*|talent|apply|join\w*|people|office|'
                           r'hiring|work|enquir\w*|sales|connect|mail|help)@', re.I)
DM_LEADS = os.path.join(STATE, 'dm_leads.json')


def _dm_lead(p, match, why):
    """The person LinkedIn shows as the job poster: a real hiring manager or in-house recruiter (generic inboxes
    like info@ and careers@ replied about 3% of the time). dm_outreach.py sends them a connection note."""
    return dict(source='linkedin_hiring_team', author=p['poster'].get('name', ''), url=p['poster']['url'], company=p.get('company', ''),
                title=p.get('title', ''), job_url=p.get('url', ''), level=p.get('level', ''), match=match, why=why,
                text=(p.get('text') or '')[:500], seen_at=time.strftime('%Y-%m-%d %H:%M'))


def _save_dm_leads(new):
    if not new:
        return
    try:
        cur = json.load(open(DM_LEADS))
    except Exception:
        cur = []
    have = {x['url'] for x in cur}
    cur = [x for x in new if x['url'] not in have] + cur
    json.dump(cur[:500], open(DM_LEADS, 'w'), indent=1, ensure_ascii=False)


def _save_no_email(new):
    if not new:
        return
    try:
        cur = json.load(open(LEADS_NO_EMAIL))
    except Exception:
        cur = []
    have = {(x.get('author'), x.get('text', '')[:120]) for x in cur}
    cur = [x for x in new if (x.get('author'), x.get('text', '')[:120]) not in have] + cur
    json.dump(cur[:200], open(LEADS_NO_EMAIL, 'w'), indent=1, ensure_ascii=False)


def draft_one(local_llm, post, source_label, s):
    """Model judges domain fit and writes the email. Returns a draft dict or None. Malformed model output
    raises; the caller treats that as 'skip this post'."""
    verdict = local_llm.chat(
        f"Job post from {source_label}:\n---\n{post['text'][:2500]}\n---\n"
        f"Decide 'domain': which ONE of {', '.join(candidate.domain_keys() + ['other'])} best "
        "describes what this role builds day to day (go by required skills and duties, not buzzwords). If "
        "the main stack is something the candidate has never used (anything not backed by the facts below), "
        "domain MUST be 'other'. Set worth_drafting true only if domain is not "
        "'other' and the role is an engineering job (not an internship, not unpaid). Also give the company "
        "name and the role title as written in the post (use '' if not stated). Reply with the JSON only.\n" + FACTS,
        json_schema=FILTER_SCHEMA, max_tokens=400, temperature=0.2)
    if verdict.get('domain') == 'other' or not verdict.get('worth_drafting'):
        return None, verdict
    loc = location_line(post['match'])
    body = local_llm.chat(
        f"Job post:\n---\n{post['text'][:2500]}\n---\n{FACTS}\n"
        f"Write a cold email body (no subject) from {candidate.FULL} to whoever posted this, under 110 words: one line "
        "about their post or product, then 2-3 sentences mapping ONE or TWO of the listed facts to what "
        f"they need (do not invent anything that is not listed), then exactly this line: \"{loc}\", then "
        f"\"{candidate.get('messages.cta')}\", then these lines:\n{candidate.signature()}",
        max_tokens=400, temperature=0.7)
    body = format_body(body)
    subject = local_llm.chat(
        f"Write ONE lowercase email subject line, under 9 words, no quotes, for this cold email:\n{body}",
        max_tokens=40, temperature=0.4).strip().strip('"').lower()
    founding = re.search(r'found(ing|er)', post['text'], re.I)
    return dict(company=verdict.get('company') or '?', role=verdict.get('role') or '?',
                location='Remote' if post['match'] == 'remote' else cfg.CITIES[post['match']][0],
                match=post['match'], person=post.get('author', ''), to=post['email'], subject=subject,
                body=body.strip(), email_in_post=post['email'] in post['text'], email_found_on=post.get('email_found_on', ''),
                attach=candidate.resume('founding' if founding else verdict.get('domain') or 'experienced'),
                source_url=post.get('url', ''), post_date=(post.get('created') or '')[:10], source=source_label,
                post_excerpt=post['text'][:600], domain=verdict.get('domain'), confidence='LOCAL-MODEL'), verdict


def format_body(body):
    """The model sometimes returns the whole email as one line. Put the closing lines where a person would."""
    b = re.sub(r'[ \t]+', ' ', (body or '').strip())
    loc = "I'm in " + candidate.CITY if candidate.CITY else ''
    sig = candidate.signature().split('\n')
    for line in [x for x in (loc, candidate.get('messages.cta', '')) + tuple(sig) if x]:
        b = re.sub(r'\s*' + re.escape(line), '\n' + line, b, count=1, flags=re.I) if line.lower() in b.lower() else b
    if loc:
        b = re.sub(r'\n(' + re.escape(loc) + r'[^\n]*)', r'\n\n\1', b, count=1)
    b = re.sub(r'\n(' + re.escape(sig[0]) + r')', r'\n\n\1', b, count=1)
    return re.sub(r'\n{3,}', '\n\n', b).strip()


# ---------- template writer (default: instant, no model, and only the facts you wrote in profile.json) ----------
NOT_HIS_STACK = candidate.not_my_stack()
DOMAIN_RULES = [(k, pat) for k, pat, _ in candidate.domains()]
ROLE_IN_TEXT = re.compile(r'(?:hiring|looking for|seeking|need)\s+(?:an?\s+|our\s+|a\s+few\s+)?((?:[A-Z][\w.+/-]*\s){0,4}(?:Engineers?|Developers?|SDE\s?\w*))')


def _clean_role(t):
    t = re.sub(r'\(.*?\)|\[.*?\]', '', t or '')
    t = re.split(r'\s[|\u2013-]\s|,\s|:\s', t)[0]
    t = re.sub(r'\b(remote|hybrid|on-?site|urgent|immediate joiner|wfh)\b', '', t, flags=re.I)
    return re.sub(r'\s+', ' ', t).strip(' -|,') or 'engineer'


ENG_TITLE_WORDS = re.compile(r'engineer|developer|\bsde\b|programmer|coder|full[- ]?stack|back[- ]?end|front[- ]?end|software|'
                             r'machine learning|\bml\b|data scien', re.I)


def classify(title, text):
    """-> domain key from profile.json, or 'other' (a stack you haven't used, or not an engineering job).
    With a title, the TITLE must be an engineering role (a "Lending Manager" post once got an email because
    its description mentioned engineers). The description only refines a generic title's domain."""
    head = (text or '')[:1500]
    if title:
        if NOT_HIS_STACK.search(title) or not ENG_TITLE_WORDS.search(title):
            return 'other'
        dom = next((name for name, pat in DOMAIN_RULES if pat.search(title)), 'other')
        if dom == 'fullstack_web' and re.fullmatch(r'\s*(software|sde|associate software|junior software)?\s*(engineer|developer|sde)\s*(i|ii|1|2)?\s*', _clean_role(title), re.I):
            dom = next((name for name, pat in DOMAIN_RULES[:-1] if pat.search(head)), dom)  # generic title: use the description
        return dom
    if not re.search(r'engineer|developer|sde|programmer', (title or '') + ' ' + head[:400], re.I):
        return 'other'
    for name, pat in DOMAIN_RULES:
        if pat.search(head):
            return name
    return 'other'


def draft_template(post, source_label, s):
    text = post.get('text') or ''
    title = post.get('title') or ''
    if not title:
        m = ROLE_IN_TEXT.search(text[:1500])
        title = m.group(1) if m else ''
    company = post.get('company') or ''
    if not company:
        dom = post['email'].split('@')[1]
        company = '' if dom in FREEMAIL else dom.split('.')[0].capitalize()
    domain = classify(title, text)
    if domain == 'other':
        return None, dict(domain='other', reason=f'not your stack or not engineering: {title[:80]}')
    import roles
    if title and post.get('title') and not roles.title_ok(title, s):
        return None, dict(domain=domain, reason=f'role not selected on the dashboard: {title[:80]}')
    as_ = roles.treat_as(post.get('level') or roles.job_level(title, text), s)
    if not as_:
        return None, dict(domain=domain, reason='"Apply as" is Fresher and this is not an entry-level job')
    role = _clean_role(title) if title else 'engineer'
    person = post.get('author') or ''
    first = person.split()[0] if person and source_label in ('linkedin', 'x', 'reddit') and ' ' in person and person[0].isupper() else ''
    hi = f'Hi {first},' if first else (f'Hi {company} team,' if company else 'Hi there,')
    art = 'an' if role[:1].lower() in 'aeiou' else 'a'
    at = f' at {company}' if company else ''
    opener = (f"saw you're hiring {art} {role}{at}." if source_label not in ('linkedin', 'x', 'reddit')
              else f"saw your post about hiring {art} {role}{at}.")
    d = candidate.domain(domain)
    cta, sig = candidate.get('messages.cta', 'Worth a quick 15 min chat?'), candidate.signature()
    current = candidate.get('current_job.line', '')
    facts = d['facts'] if as_ != 'fresher' or not current else d['facts'].replace(' ' + current, '')
    if as_ == 'fresher':
        # fresher framing: "recent grad who already ships", internships during the degree
        prefix = candidate.get('fresher.intern_prefix', '')
        if prefix and facts.startswith('At '):
            facts = prefix + ' ' + facts[3:]
        extra = candidate.get('fresher.extra', '')
        body = (f"{hi}\n\n{opener} {candidate.get('fresher.intro', '')} {facts}{' ' + extra if extra else ''}\n\n"
                f"{location_line(post['match'])}.\n{cta}\n\n{sig}")
        subject = f"{role.lower()[:40]} role, {candidate.get('fresher.hook', 'recent grad who already ships')}"
    else:
        body = f"{hi}\n\n{opener} {facts}\n\n{location_line(post['match'])}.\n{cta}\n\n{sig}"
        subject = f"{role.lower()[:40]} role, {d.get('hook', 'built this in production')}"
    founding = re.search(r'found(ing|er)', text, re.I)
    attach = candidate.resume('fresher') if as_ == 'fresher' else candidate.resume('founding') if founding else (d.get('resume') or candidate.resume('default'))
    loc = 'Remote' if post['match'] == 'remote' else cfg.CITIES[post['match']][0]
    return dict(company=company or '?', role=role, location=loc, match=post['match'], person=person, to=post['email'],
                subject=subject, body=body, email_in_post=post['email'] in text, email_found_on=post.get('email_found_on', ''),
                attach=attach, applied_as=as_,
                source_url=post.get('url', ''), post_date=(post.get('created') or '')[:10], source=source_label,
                post_excerpt=text[:600], domain=domain, confidence='TEMPLATE'), dict(domain=domain, reason='template')


def write_draft(local_llm, post, source_label, s):
    """Template by default (instant); the local model only if settings.writer == 'local_model'."""
    if s.get('writer', 'template') == 'local_model':
        local_llm.start()
        return draft_one(local_llm, post, source_label, s)
    return draft_template(post, source_label, s)


def write_batch(out_dir, tag, drafts):
    stamp = time.strftime('%Y-%m-%d-%H%M')
    jpath = f'{out_dir}/COLD-local-{tag}-{stamp}.json'
    json.dump(drafts, open(jpath, 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    md = [f'# Draft batch, {tag}, {stamp}\n',
          'Open each source link before sending. Recipient emails were copied from the post itself, but role fit '
          'is the model\'s judgement. Review and send from the dashboard (http://127.0.0.1:8787).\n']
    for d in drafts:
        md.append(f"## {d['company']} | {d['role']}\nSource: {d['source_url']} ({d['post_date']})\n"
                  f"To: {d['to']}\nSubject: {d['subject']}\n\n{d['body']}\n")
    open(jpath[:-5] + '.md', 'w', encoding='utf-8').write('\n'.join(md))
    return jpath


def record_run(source, counts, drafted, status='ok', error='', batch='', auto_sent=0, seconds=0):
    os.makedirs(STATE, exist_ok=True)
    rec = dict(at=time.strftime('%Y-%m-%d %H:%M:%S'), source=source, status=status, error=error[:300],
               drafted=drafted, auto_sent=auto_sent, batch=os.path.basename(batch) if batch else '',
               seconds=round(seconds), **counts)
    with open(RUNS_PATH, 'a') as f:
        f.write(json.dumps(rec) + '\n')
    log(OUT, f"{source}: {status} | posts {counts.get('posts', 0)}, candidates {counts.get('candidates', 0)}, "
             f"drafted {drafted}, auto-sent {auto_sent}" + (f" | {error[:200]}" if error else '') + (f" -> {os.path.basename(batch)}" if batch else ''))


def log(out_dir, msg):
    """One line per event in local-run.log. Only echoes to stdout when run by hand: under launchd, stdout is
    already redirected into the same file (echoing would double every line)."""
    line = f'{time.strftime("%Y-%m-%d %H:%M")} | {msg}\n'
    with open(f'{out_dir}/local-run.log', 'a') as f:
        f.write(line)
    if sys.stdout.isatty():
        print(line, end='')


# Real posts the rules once let through. `python3 judge.py --selftest` must print all PASS.
SELFTEST = [
    ('Antithesis | Design Engineer | Remote or In Office (US, UK)', 'reject'),
    ('TheraPlug | Founding CTO / Technical Lead | Detroit preferred; remote considered | Equity-first, pre-funding', 'reject'),
    ('getregistered | Devops Engineer | Remote - UK or EU', 'reject'),
    ('Odette | Integration Engineer | HYBRID (NC) / REMOTE | US citizens, clearable, East Coast-based', 'reject'),
    ('Strictly on-site at our Hyderabad office. No remote, hybrid or work-from-home arrangements.', 'reject'),
    ('Location: Pakistan & Vietnam | Rate: $15 USD/hour | 100% Remote', 'reject'),
    ('Memorang | Product Engineers | Los Angeles (or US remote for exceptional hires) | Remote-first culture', 'reject'),
    ('AssureNode is hiring a Founding Engineer (Backend, TypeScript). Mumbai hybrid preferred, remote within India is open.', 'accept'),
    ('We are hiring a backend engineer, fully remote, India. 1-3 years. Email jobs@acme.ai', 'accept'),
    ('Navige | Founding Product Engineer | UK focused but happy to consider people from elsewhere | remote | anywhere', 'accept'),
]


def selftest():
    s = cfg.load()
    s = dict(s, locations=['remote'], any_location=False)
    ok = True
    for text, want in SELFTEST:
        rejected = (not location_match(text, s) or bool(SENIOR.search(text)) or
                    (bool(SENIOR_TITLE.search(text[:400])) and not JUNIOR_OK.search(text)) or bool(UNPAID.search(text)) or
                    any(int(m.group(1)) < 25 for m in LOW_RATE.finditer(text)))
        got = 'reject' if rejected else 'accept'
        ok &= got == want
        print(('PASS' if got == want else 'FAIL') + f'  want {want:6} got {got:6} | {text[:80]}')
    return ok


if __name__ == '__main__' and '--selftest' in sys.argv:
    sys.exit(0 if selftest() else 1)
