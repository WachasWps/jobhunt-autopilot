#!/usr/bin/env python3
"""Sending drafts from the local pipelines, with guards. Used two ways:
- automatically after each run, only when "Auto-send" is ON in the dashboard settings;
- by the dashboard's Send button on a single draft (you clicked it, so the daily cap doesn't apply).

Every send goes through the same tools a Claude session uses (lint_drafts.py, gmail_tool.py, dash.py), so
the checks are identical: no dashes, no credit-split overclaims, no confidential names, a real MX record,
never contacted before (tracker + your Gmail Sent folder), resume attached, logged to the tracker.

Extra guards for AUTOMATIC sends only:
- the recipient address must appear word for word in the original post (the model never picks it);
- at most `daily_send_cap` automatic sends per day;
- lint must be completely clean (a manual send may go out with only a "long body" note).

  python3 auto_send.py send <batch.json> <index>     # what the dashboard's Send button runs
  python3 auto_send.py batch <batch.json>            # what the runners call when auto-send is on
"""
import json, os, re, subprocess, sys, time
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings as cfg

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
STATUS_PATH = os.path.join(cfg.STATE_DIR, 'draft_status.json')
SOFT_LINT = re.compile(r'long body')


def load_status():
    try:
        return json.load(open(STATUS_PATH))
    except Exception:
        return {}


def set_status(file, idx, status, reason=''):
    st = load_status()
    st[f'{os.path.basename(file)}#{idx}'] = dict(status=status, reason=reason[:400], at=time.strftime('%Y-%m-%d %H:%M'))
    os.makedirs(cfg.STATE_DIR, exist_ok=True)
    json.dump(st, open(STATUS_PATH + '.tmp', 'w'), indent=1)
    os.replace(STATUS_PATH + '.tmp', STATUS_PATH)


GENERIC = re.compile(r'^(info|hello|hi|contact|careers?|jobs?|hr|team|support|admin|recruit\w*|talent|apply|join\w*|people|office|'
                     r'hiring|work|enquir\w*|sales|connect|mail|help)@', re.I)


def generic_sent_today():
    """Cold emails to info@/careers@-style inboxes sent today (they got ~3% replies vs 11-18% for a named person)."""
    import csv
    from common import APPLIED as path
    today = date.today().isoformat()
    try:
        return sum(1 for r in csv.DictReader(open(path, encoding='utf-8'))
                   if r.get('date', '') == today and r.get('status', '').startswith('EMAILED') and GENERIC.match((r.get('url') or '')[7:]))
    except Exception:
        return 0


def auto_sent_today():
    today = date.today().isoformat()
    return sum(1 for v in load_status().values() if v.get('status') == 'sent' and v.get('auto') and v.get('at', '').startswith(today))


def _py(*args, timeout=180):
    try:
        r = subprocess.run([sys.executable, *args], capture_output=True, text=True, timeout=timeout, cwd=ROOT)
    except subprocess.TimeoutExpired as e:  # never crash the run; the caller decides what a timeout means
        part = ((e.stdout or b'') + (e.stderr or b'')) if isinstance(e.stdout, bytes) else ((e.stdout or '') + (e.stderr or ''))
        part = part.decode('utf-8', 'ignore') if isinstance(part, bytes) else part
        return -9, ('TIMEOUT ' + part).strip()
    return r.returncode, (r.stdout + r.stderr).strip()


def in_sent(addr):
    """True if Gmail's Sent folder has mail to addr (used to settle a send whose process timed out)."""
    import imaplib
    try:
        from gmail_tool import ME, password
        m = imaplib.IMAP4_SSL('imap.gmail.com', timeout=60)
        m.login(ME, password())
        m.select('"[Gmail]/All Mail"', readonly=True)
        typ, data = m.search(None, 'X-GM-RAW', f'"in:sent to:{addr}"')
        m.logout()
        return bool(data and data[0].split())
    except Exception:
        return False


def send_one(batch_path, idx, auto=False):
    """Returns (status, message). status in sent | held | skipped | failed."""
    drafts = json.load(open(batch_path, encoding='utf-8'))
    d = drafts[idx]
    key = f'{os.path.basename(batch_path)}#{idx}'
    prev = load_status().get(key, {})
    if prev.get('status') in ('sent', 'rejected'):
        return 'skipped', f"already {prev['status']}"
    if auto and GENERIC.match(d.get('to') or '') and generic_sent_today() >= cfg.load().get('generic_inbox_daily_cap', 5):
        set_status(batch_path, idx, 'held', 'generic inbox (info@/careers@) daily cap reached; the job poster gets a LinkedIn note instead when there is one')
        return 'held', 'generic inbox daily cap'
    if auto and not (d.get('email_in_post') or d.get('email_found_on')):
        set_status(batch_path, idx, 'held', 'recipient email is neither in the post nor published by the company')
        return 'held', 'recipient email not in the post or on the company site'

    import tempfile
    tmp = os.path.join(tempfile.gettempdir(), f'autopilot-send-{int(time.time() * 1000)}.json')
    json.dump([d], open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    lint_args = [os.path.join(TOOLS, 'lint_drafts.py'), tmp, '--exclude', os.path.abspath(batch_path)]
    import candidate
    if d.get('match') not in (None, 'remote', candidate.city_key()):
        lint_args.append('--allow-relocate')  # you picked that city on the dashboard
    _, lint_out = _py(*lint_args)
    problems = [l.strip()[2:] for l in lint_out.splitlines() if l.strip().startswith('- ')]
    hard = [p for p in problems if not SOFT_LINT.search(p)]
    if hard or (auto and problems):
        set_status(batch_path, idx, 'held', '; '.join(problems))
        return 'held', 'lint: ' + '; '.join(problems)

    code, out = _py(os.path.join(TOOLS, 'gmail_tool.py'), 'send', tmp, '--gap', '1-2', timeout=240)
    if 'SENT' not in out and out.startswith('TIMEOUT') and in_sent(d['to']):
        # it went out but the process was killed before it recorded the send: record it now
        state = re.sub(r'\.json$', '', tmp) + '.sent.json'
        json.dump({d['to']: dict(at=time.strftime('%Y-%m-%dT%H:%M:%S'), msgid='', company=d.get('company', ''))}, open(state, 'w'))
        out = 'SENT (recovered after a timeout; found in Gmail Sent)'
    if 'SENT' not in out:
        status = 'skipped' if 'skip' in out else 'failed'
        set_status(batch_path, idx, status, out[-300:])
        return status, out[-300:]
    _py(os.path.join(TOOLS, 'dash.py'), 'add-batch', tmp, '--only-sent', '--follow', '5')
    st = load_status()
    st[key] = dict(status='sent', auto=auto, reason='', at=time.strftime('%Y-%m-%d %H:%M'))
    json.dump(st, open(STATUS_PATH, 'w'), indent=1)
    return 'sent', f"sent to {d['to']}"


def reject(batch_path, idx, reason='rejected from dashboard'):
    set_status(batch_path, idx, 'rejected', reason)


def process_batch(batch_path):
    """Auto-send what qualifies in a fresh batch. Returns number sent. Does nothing if auto-send is off."""
    s = cfg.load()
    if not s['auto_send']:
        return 0
    sent = 0
    for i, _ in enumerate(json.load(open(batch_path, encoding='utf-8'))):
        if auto_sent_today() >= s['daily_send_cap']:
            set_status(batch_path, i, 'held', f"daily auto-send cap ({s['daily_send_cap']}) reached")
            continue
        status, _ = send_one(batch_path, i, auto=True)
        if status == 'sent':
            sent += 1
            time.sleep(45)  # spread sends out, never a burst
    return sent


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) == 3 and a[0] == 'send':
        st, msg = send_one(a[1], int(a[2]))
        print(json.dumps(dict(status=st, message=msg)))
    elif len(a) == 2 and a[0] == 'batch':
        print(process_batch(a[1]))
    else:
        sys.exit(__doc__)
