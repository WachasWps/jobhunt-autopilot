#!/usr/bin/env python3
"""Application tracker: every application in data/applications.csv (cold emails, LinkedIn Easy Apply, DMs, portal
applications) joined with what actually happened in Gmail. Read-only on Gmail (IMAP), zero Claude tokens.

Status per application, newest evidence wins:
  bounced      the address bounced (mailer-daemon names it)
  auto_reply   only an automatic acknowledgement came back
  rejected     "not moving forward", "unfortunately", LinkedIn "application_rejected" update
  next_step    a form, assignment, call or interview was asked for
  replied      a person wrote back (anything else)
  viewed       LinkedIn says the employer viewed the Easy Apply application
  sent         nothing back yet
needs_action is set when the last message in the thread is theirs and asks for something (next_step or replied).

    python3 app_tracker.py            # writes state/applications.json
"""
import csv, email, imaplib, json, os, re, socket, time
from email.header import decode_header, make_header
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

IST = timezone(timedelta(hours=5, minutes=30))
socket.setdefaulttimeout(90)  # every network read gives up instead of hanging the 30-min job

TOOLS = os.path.dirname(os.path.abspath(__file__))
import sys; sys.path.insert(0, TOOLS)  # noqa: E702
from common import APPLIED, ROOT  # noqa: E402
import settings as _cfg  # noqa: E402
OUT = os.path.join(_cfg.STATE_DIR, 'applications.json')
from common import ME  # noqa: E402
SINCE = '2026/10/01'

AUTO = re.compile(r'automatic reply|auto.?reply|out of (the )?office|thanks for your (email|message|note|mail)|thank you for (contacting|reaching|your (email|application|interest|message))|'
                  r'thanks for (contacting|reaching|applying)|(we|we\'ve) (have )?received your|application (received|submitted|confirmation)|'
                  r'confirmation of application|ticket|support request|we will get back|get back to you (shortly|soon)|do not reply|noreply', re.I)
REJECT = re.compile(r'not (to )?(move|moving) forward|unfortunately|decided not to|other candidates|not (be )?a (good )?fit|position has been filled|'
                    r'will not be (moving|proceeding)|not (be )?proceed|regret to inform|no longer (considering|available)|application_rejected', re.I)
NEXT = re.compile(r'next step|assignment|assessment|take.?home|fill (out|in) (this|the|a) (short )?form|docs\.google\.com/forms|schedule (a|an)|'
                  r'calendly|cal\.com|book a (slot|time)|interview|availability|available (for|to) (a )?(call|chat)|quick call|introductory call|'
                  r'clarify a few|couple of questions|few questions', re.I)
WAITING = re.compile(r'will (reach|get) back|get back to you|reach back|will be in touch|keep you posted|expect (some )?delays|'
                     r'we will (contact|reach out|let you know)|shortlist(ed)? (candidates )?(sometime )?next week|reviewing (your|each|all)', re.I)
MARKETING = re.compile(r'sale|offer|% off|newsletter|webinar|unsubscribe|black fri|deal', re.I)
FREEMAIL = {'gmail.com', 'yahoo.com', 'outlook.com', 'hotmail.com', 'icloud.com', 'proton.me', 'protonmail.com', 'live.com'}


def _s(h):
    try:
        return re.sub(r'\s+', ' ', str(make_header(decode_header(h or '')))).strip()
    except Exception:
        return str(h or '')


def _norm(name):
    return re.sub(r'[^a-z0-9]', '', re.sub(r'\b(pvt|private|ltd|limited|inc|llc|technologies|technology|solutions|labs?|ai|india)\b', '', (name or '').lower()))


def load_apps():
    apps = []
    for i, r in enumerate(csv.DictReader(open(APPLIED, encoding='utf-8'))):
        url, st, notes = r.get('url') or '', (r.get('status') or '').upper(), r.get('notes') or ''
        to = url[7:].lower() if url.startswith('mailto:') else ''
        if 'easy apply' in notes.lower():
            channel = 'easy_apply'
        elif st == 'DM_SENT':
            channel = 'dm'
        elif to:
            channel = 'email'
        else:
            channel = 'portal'
        dom = to.split('@')[1] if '@' in to else ''
        apps.append(dict(id=i, key=f"{r.get('date', '')}|{r.get('company', '')}|{url}", date=r.get('date', ''), company=r.get('company', ''), role=re.sub(r'\s*\(cold email to .*?\)\s*$', '', r.get('role', '')),
                         location=r.get('location', ''), channel=channel, to=to, domain='' if dom in FREEMAIL else dom, url=url,
                         csv_status=st, notes=notes[:300], status='sent', events=[], needs_action=False, action=''))
    return apps


def scan():
    from gmail_tool import password
    pw = password()
    # Nov 29: with no timeout, one stalled IMAP read hung this script for 40 h, and the local job's lock with it
    M = imaplib.IMAP4_SSL('imap.gmail.com', timeout=60)
    M.login(ME, pw)
    M.select('"[Gmail]/All Mail"', readonly=True)
    typ, data = M.search(None, 'X-GM-RAW', f'"after:{SINCE}"')
    ids = data[0].split()
    msgs = []
    for k in range(0, len(ids), 500):
        typ, d = M.fetch(b','.join(ids[k:k + 500]), '(X-GM-THRID BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])')
        for it in d:
            if not isinstance(it, tuple):
                continue
            meta = it[0].decode()
            h = email.message_from_bytes(it[1])
            thr = re.search(r'X-GM-THRID (\d+)', meta)
            seq = meta.split()[0]
            try:  # IST everywhere: a US-dated reply must not look older than the IST-dated send
                when = parsedate_to_datetime(h['Date']).astimezone(IST).strftime('%Y-%m-%d %H:%M')
            except Exception:
                when = ''
            msgs.append(dict(seq=seq, thread=thr.group(1) if thr else '', frm=parseaddr(str(h['From'] or ''))[1].lower(),
                             to=[a.lower() for _, a in getaddresses([str(h['To'] or '')])], subject=_s(h['Subject']), date=when))
    return M, msgs


def snippet(M, seq, n=1500):
    typ, d = M.fetch(seq, '(BODY.PEEK[TEXT]<0.20000>)')
    raw = d[0][1].decode('utf-8', 'ignore') if d and isinstance(d[0], tuple) else ''
    raw = re.sub(r'=\r?\n', '', raw)
    raw = re.sub(r'(?is)<(style|head)[^>]*>.*?</\1>', ' ', raw)
    raw = re.sub(r'<[^>]+>', ' ', raw)
    raw = re.split(r'\nOn .{5,90}wrote:|-{3,} ?On |\n>', raw)[0]
    return re.sub(r'\s+', ' ', raw)[:n]


def classify(subject, text):
    blob = f'{subject}\n{text}'
    if REJECT.search(blob):
        return 'rejected'
    if NEXT.search(text) and not AUTO.search(subject):
        return 'next_step'  # the body asks for something (subject lines echo our own words, e.g. "assignment")
    if WAITING.search(text):
        return 'waiting'
    if AUTO.search(blob) or MARKETING.search(subject):
        return 'auto_reply'
    return 'replied'


RANK = dict(sent=0, auto_reply=1, viewed=2, waiting=3, bounced=4, replied=5, rejected=6, next_step=7)


def main():
    apps = load_apps()
    by_dom = {}
    for a in apps:
        if a['domain']:
            by_dom.setdefault(a['domain'], []).append(a)
    by_name = {}
    for a in apps:
        if a['channel'] in ('easy_apply', 'portal') and _norm(a['company']):
            by_name.setdefault(_norm(a['company']), []).append(a)
    M, msgs = scan()
    last_mine = {}  # thread -> latest date of a message I sent
    for m in msgs:
        if m['frm'] == ME:
            last_mine[m['thread']] = max(last_mine.get(m['thread'], ''), m['date'])
    addr_to_app = {a['to']: a for a in apps if a['to']}
    for m in msgs:
        if m['frm'] == ME:
            continue
        fd = m['frm'].split('@')[-1]
        # bounces name the address that failed
        if re.match(r'(mailer-daemon|postmaster)@', m['frm']) or 'undeliverable' in m['subject'].lower() or 'delivery status' in m['subject'].lower():
            text = snippet(M, m['seq'], 4000).lower()
            for addr, a in addr_to_app.items():
                if addr in text and a['date'] <= m['date'][:10]:
                    a['events'].append(dict(date=m['date'], kind='bounced', subject=m['subject'], text=''))
            continue
        # LinkedIn job updates for Easy Apply
        if fd.endswith('linkedin.com') and m['frm'].startswith('jobs-noreply'):
            mt = re.match(r'your application to (.+?) at (.+)$', m['subject'], re.I)
            mv = re.search(r'application was viewed by (.+)$|(.+?) viewed your application', m['subject'], re.I)
            if mt or mv:
                comp = _norm(mt.group(2) if mt else (mv.group(1) or mv.group(2)))
                for a in by_name.get(comp, []):
                    if mt:
                        kind = 'rejected' if 'application_rejected' in snippet(M, m['seq'], 6000) else 'replied'
                    else:
                        kind = 'viewed'
                    a['events'].append(dict(date=m['date'], kind=kind, subject=m['subject'], text='via LinkedIn'))
            continue
        cands = [a for d, lst in by_dom.items() if fd == d or fd.endswith('.' + d) for a in lst]
        if not cands:
            continue
        text = snippet(M, m['seq'])
        kind = classify(m['subject'], text)
        for a in cands:
            if a['date'] <= m['date'][:10]:
                a['events'].append(dict(date=m['date'], kind=kind, subject=m['subject'], text=text[:400], thread=m['thread']))
    M.logout()
    for a in apps:
        ev = sorted(a['events'], key=lambda e: e['date'])
        a['events'] = ev[-8:]
        if ev:
            best = max(ev, key=lambda e: (RANK.get(e['kind'], 0), e['date']))
            a['status'] = best['kind']
            last = ev[-1]
            a['last_event'] = last['date']
            fresh = last['date'] >= (datetime.now(IST) - timedelta(days=21)).strftime('%Y-%m-%d')
            if fresh and last['kind'] in ('next_step', 'replied') and last_mine.get(last.get('thread', ''), '') < last['date']:
                a['needs_action'] = True
                a['action'] = ('They asked for a next step: ' if last['kind'] == 'next_step' else 'They replied: ') + last['subject'][:90]
        elif a['csv_status'] in ('NEXT_STEP',):
            a['status'] = 'next_step'
        if a['csv_status'] == 'NEXT_STEP' and a['status'] not in ('rejected',):
            a['status'] = 'next_step'
    out = dict(updated=time.strftime('%Y-%m-%d %H:%M'), apps=apps)
    json.dump(out, open(OUT + '.tmp', 'w'), ensure_ascii=False)
    os.replace(OUT + '.tmp', OUT)
    from collections import Counter
    c = Counter((a['channel'], a['status']) for a in apps)
    print('apps', len(apps), dict(c), '| needs action', sum(a['needs_action'] for a in apps))
    return out


if __name__ == '__main__':
    main()
