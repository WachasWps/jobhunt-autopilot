#!/usr/bin/env python3
"""Send cold emails, in-thread follow-ups, and check replies from your Gmail (profile.json "email"), no browser.

Needs a Gmail app password (myaccount.google.com/apppasswords; 2-Step Verification must be on), either in the
GMAIL_APP_PASSWORD environment variable or in ~/.gmail-app-pass (chmod 600). It is never printed or logged.

  python3 autopilot/gmail_tool.py send BATCH.json [--only 0,3] [--dry-run] [--gap 40-90]
      Sends each draft {to, subject, body, attach}. Skips any address already in Sent (safety) and anything
      already recorded in BATCH.sent.json. Waits a random gap between sends (seconds) so it never bursts.
  python3 autopilot/gmail_tool.py followup FOLLOWUPS.json [--dry-run]
      Each item {to, body}. Replies in the existing thread (Re: + In-Reply-To/References) to the latest email
      sent to that address. Skips if they already replied or we already followed up.
  python3 autopilot/gmail_tool.py replies [--since 2026/10/27]
      Lists inbox mail from any domain we contacted (plus bounces), newest first, one compact block each.
  python3 autopilot/gmail_tool.py due [--min-days 5] [--since 2026/10/27]
      Cold emails with no reply yet, sent at least N days ago, not followed up: follow-up candidates.
"""
import argparse, email, imaplib, json, os, random, re, smtplib, ssl, sys, time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import default as POLICY
from email.utils import formatdate, getaddresses, make_msgid, parsedate_to_datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import candidate
from common import ME, ROOT, contacted_index, company_domain

PASS_FILE = os.path.expanduser('~/.gmail-app-pass')
ALL = '"[Gmail]/All Mail"'


def password():
    if os.environ.get('GMAIL_APP_PASSWORD'):
        return os.environ['GMAIL_APP_PASSWORD'].strip().replace(' ', '')
    if not os.path.exists(PASS_FILE):
        sys.exit(f'Missing {PASS_FILE}. Create a Gmail app password and save it there (chmod 600), '
                 'or set GMAIL_APP_PASSWORD.')
    return open(PASS_FILE).read().strip().replace(' ', '')


def imap():
    m = imaplib.IMAP4_SSL('imap.gmail.com', timeout=60)
    m.login(ME, password())
    m.select(ALL, readonly=True)
    return m


def gsearch(m, query):
    typ, data = m.uid('SEARCH', 'X-GM-RAW', '"' + query.replace('"', '') + '"')
    return data[0].split() if typ == 'OK' and data and data[0] else []


def headers(m, uids, with_text=False):
    out = []
    for i in range(0, len(uids), 50):
        chunk = b','.join(uids[i:i + 50])
        part = 'BODY.PEEK[]' if with_text else 'BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT DATE FROM TO CC REFERENCES IN-REPLY-TO)]'
        typ, data = m.uid('FETCH', chunk, f'({part} X-GM-THRID)')
        for item in data:
            if not isinstance(item, tuple):
                continue
            meta = item[0].decode()
            msg = email.message_from_bytes(item[1], policy=POLICY)
            thr = re.search(r'X-GM-THRID (\d+)', meta)
            try:
                when = parsedate_to_datetime(msg['Date'])
            except Exception:
                when = datetime.now(timezone.utc)
            rec = dict(msgid=msg['Message-ID'], subject=str(msg['Subject'] or ''), date=when, thread=thr.group(1) if thr else '',
                       frm=[a.lower() for _, a in getaddresses([str(msg['From'] or '')])],
                       to=[a.lower() for _, a in getaddresses([str(msg['To'] or ''), str(msg['Cc'] or '')])],
                       refs=str(msg['References'] or ''))
            if with_text:
                body = msg.get_body(preferencelist=('plain', 'html'))
                txt = body.get_content() if body else ''
                txt = re.sub(r'<[^>]+>', ' ', txt) if body and body.get_content_type() == 'text/html' else txt
                txt = re.split(r'\nOn .{5,80}wrote:|\n-----Original|\n>', txt)[0]
                rec['text'] = re.sub(r'\s+', ' ', txt).strip()
            out.append(rec)
    return out


def smtp_send(msg):
    # Timeouts everywhere: on Nov 29 a send hung after the mail went out (no socket timeout, QUIT never answered),
    # the caller's 240 s limit killed it and the run crashed. Once send_message returns the mail is sent, so a
    # slow goodbye from the server must not count as a failure.
    s = smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ssl.create_default_context(), timeout=60)
    try:
        s.login(ME, password())
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            s.close()


def build(to, subject, body, attach=None, reply_to=None, refs=''):
    msg = EmailMessage()
    msg['From'] = f'{candidate.FULL} <{ME}>' if candidate.FULL else ME
    msg['To'] = to
    msg['Subject'] = subject
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain='gmail.com')
    if reply_to:
        msg['In-Reply-To'] = reply_to
        msg['References'] = (refs + ' ' + reply_to).strip()
    msg.set_content(body)
    if attach:
        path = attach if attach.startswith('/') else f'{ROOT}/{attach}'
        with open(path, 'rb') as f:
            msg.add_attachment(f.read(), maintype='application', subtype='pdf', filename=os.path.basename(path))
    return msg


def parse_gap(g):
    lo, _, hi = g.partition('-')
    return float(lo), float(hi or lo)


def cmd_send(a):
    if not a.dry_run:
        candidate.require_real()
    drafts = json.load(open(a.file, encoding='utf-8'))
    state_path = re.sub(r'\.json$', '', a.file) + '.sent.json'
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}
    only = {int(x) for x in a.only.split(',')} if a.only else None
    lo, hi = parse_gap(a.gap)
    m = imap()
    first = True
    for i, d in enumerate(drafts):
        to = d['to'].strip()
        if only is not None and i not in only:
            continue
        if to in state:
            print(f'skip [{i}] {to}: already sent by this tool {state[to]["at"]}')
            continue
        if gsearch(m, f'in:sent to:{to}'):
            print(f'skip [{i}] {to}: there is already mail to this address in Sent')
            continue
        if a.dry_run:
            print(f'DRY [{i}] {to} | {d["subject"]} | attach={os.path.basename(d.get("attach", "") or "-")}')
            continue
        if not first:
            time.sleep(random.uniform(lo, hi))
        first = False
        msg = build(to, d['subject'], d['body'], d.get('attach'))
        smtp_send(msg)
        state[to] = dict(at=datetime.now().isoformat(timespec='seconds'), msgid=msg['Message-ID'], company=d.get('company', ''))
        json.dump(state, open(state_path, 'w'), indent=1)
        print(f'SENT [{i}] {to} | {d["subject"]}')
    m.logout()


def cmd_followup(a):
    if not a.dry_run:
        candidate.require_real()
    items = json.load(open(a.file, encoding='utf-8'))
    m = imap()
    for it in items:
        to = it['to'].strip().lower()
        sent = sorted(headers(m, gsearch(m, f'in:sent to:{to}')), key=lambda r: r['date'])
        if not sent:
            print(f'skip {to}: nothing in Sent to this address')
            continue
        last = sent[-1]
        dom = to.split('@')[1]
        replies = [r for r in headers(m, gsearch(m, f'from:{dom} -in:sent')) if r['date'] > sent[0]['date']]
        if replies:
            print(f'skip {to}: they replied {replies[-1]["date"]:%b %d} ("{replies[-1]["subject"][:60]}")')
            continue
        if len(sent) >= 2 and not it.get('force'):
            print(f'skip {to}: already {len(sent)} emails in Sent (followed up before); add "force": true to send anyway')
            continue
        subj = last['subject'] if last['subject'].lower().startswith('re:') else 'Re: ' + last['subject']
        if a.dry_run:
            print(f'DRY {to} | {subj} | in reply to {last["date"]:%b %d}')
            continue
        smtp_send(build(to, subj, it['body'], it.get('attach'), reply_to=last['msgid'], refs=last['refs']))
        print(f'SENT follow-up {to} | {subj}')
        time.sleep(random.uniform(20, 45))
    m.logout()


def contacted_domains():
    doms = {}
    for it in contacted_index():
        for d in it['domains'] | {company_domain(e) for e in it['emails']}:
            if d:
                doms.setdefault(d, it['company'] or d)
    return doms


def cmd_replies(a):
    doms = contacted_domains()
    m = imap()
    uids = gsearch(m, f'in:inbox after:{a.since} -from:me')
    recs = headers(m, uids[-400:])
    keep = []
    for r in recs:
        f = (r['frm'] or [''])[0]
        d = f.split('@')[-1]
        dd = d[4:] if d.startswith('www.') else d
        hit = next((c for k, c in doms.items() if dd == k or dd.endswith('.' + k)), None)
        bounce = 'mailer-daemon' in f or 'postmaster' in f
        if hit or bounce:
            keep.append((r, hit or 'BOUNCE'))
    keep.sort(key=lambda x: x[0]['date'], reverse=True)
    full = {r['msgid']: r for r in headers(m, [u for u in uids[-400:]], with_text=True)} if keep else {}
    for r, who in keep:
        t = full.get(r['msgid'], {}).get('text', '')
        print(f'{r["date"]:%b %d %H:%M} | {who} | {r["frm"][0]} | {r["subject"][:70]}\n    {t[:260]}')
    print(f'{len(keep)} replies/bounces from contacted companies since {a.since}')
    m.logout()


def cmd_due(a):
    m = imap()
    sent = headers(m, gsearch(m, f'in:sent after:{a.since}'))
    inbox = headers(m, gsearch(m, f'after:{a.since} -in:sent'))
    reply_doms = {}
    for r in inbox:
        for f in r['frm']:
            reply_doms.setdefault(f.split('@')[-1], r['date'])
    by_to = {}
    for r in sent:
        for t in r['to']:
            if t != ME:
                by_to.setdefault(t, []).append(r)
    now = datetime.now(timezone.utc)
    rows = []
    for to, msgs in by_to.items():
        msgs.sort(key=lambda r: r['date'])
        dom = to.split('@')[-1]
        if not company_domain(to) and not dom.endswith('gmail.com'):
            continue
        if dom in reply_doms and reply_doms[dom] > msgs[0]['date']:
            continue
        age = (now - msgs[-1]['date']).days
        if len(msgs) == 1 and age >= a.min_days:
            rows.append((age, to, msgs[0]['subject']))
    for age, to, subj in sorted(rows, reverse=True):
        print(f'{age:>2}d  {to:<40} {subj[:70]}')
    print(f'{len(rows)} due for a follow-up (no reply, single email, >= {a.min_days} days)')
    m.logout()


def main():
    SINCE = (datetime.now() - timedelta(days=60)).strftime('%Y/%m/%d')
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('send'); s.add_argument('file'); s.add_argument('--only'); s.add_argument('--dry-run', action='store_true'); s.add_argument('--gap', default='40-90')
    f = sp.add_parser('followup'); f.add_argument('file'); f.add_argument('--dry-run', action='store_true')
    r = sp.add_parser('replies'); r.add_argument('--since', default=SINCE)
    d = sp.add_parser('due'); d.add_argument('--min-days', type=int, default=5); d.add_argument('--since', default=SINCE)
    a = p.parse_args()
    {'send': cmd_send, 'followup': cmd_followup, 'replies': cmd_replies, 'due': cmd_due}[a.cmd](a)


if __name__ == '__main__':
    main()
