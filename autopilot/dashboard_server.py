#!/usr/bin/env python3
"""Local control room for the automation. Localhost only, Python stdlib only, no AI tokens: it reads state files
and calls launchctl and the tools.

  python3 autopilot/dashboard_server.py        # http://127.0.0.1:8787

The page itself is autopilot/dashboard_ui/index.html; this file is the JSON API behind it:

GET  /api/status                 everything the page shows (jobs, settings, stats, runs, drafts, leads, sent, log)
GET  /api/log?lines=600          more of local-run.log
POST /api/toggle?job=local|social        {"enabled": true|false}   start/stop a background job (stop kills a run in flight)
POST /api/run-now?job=local|social       run once now (skipped if that job is already running)
POST /api/interval?job=local|social      {"seconds": N}   how often it repeats while on
POST /api/settings               {"locations": [...], "any_location": bool, "auto_send": bool, "daily_send_cap": int, "sources": {...}}
POST /api/draft/send             {"id": "<batch file>#<index>"}   lint + send one draft from your Gmail, log it
POST /api/draft/reject           {"id": ...}
POST /api/draft/lint             {"id": ...}
"""
import csv, json, os, plistlib, re, subprocess, sys, time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
import auto_send, candidate, roles
import settings as cfg

from common import APPLIED, OUT, ROOT  # noqa: E402
LOG_FILE = os.path.join(OUT, 'local-run.log')
RUNS = os.path.join(cfg.STATE_DIR, 'runs.jsonl')
LEADS_NO_EMAIL = os.path.join(cfg.STATE_DIR, 'leads_no_email.json')
UI = os.path.join(TOOLS, 'dashboard_ui', 'index.html')
PORT = int(os.environ.get('AUTOPILOT_PORT', 8787))
BATCH_RE = re.compile(r'COLD-local-[a-z_]+-\d{4}-\d{2}-\d{2}(-\d{4})?\.json$')

JOBS = dict(
    local=dict(label='com.jobhunt-autopilot.local', script='run_local_draft.sh', name='Job boards (no browser)',
               desc='HN "Who is hiring", Himalayas and We Work Remotely. No login, no browser. Finds the company\'s published email.', sources=['hn', 'himalayas', 'wwr'],
               min_interval=900, max_interval=86400),
    social=dict(label='com.jobhunt-autopilot.social', script='run_social_draft.sh', name='LinkedIn (jobs + posts), X, Reddit',
                desc='LinkedIn jobs (cold email + Easy Apply), hiring posts, X and Reddit, all through your real logged-in Chrome. Stops itself on any captcha or LinkedIn limit.',
                sources=['linkedin_jobs', 'easy_apply', 'dm', 'linkedin_feed', 'x_home', 'linkedin', 'x', 'reddit', 'social'], min_interval=3600, max_interval=86400),
)


def sh(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:
        return -1, '', str(e)


APPS_FILE = os.path.join(cfg.STATE_DIR, 'applications.json')
APP_OVERRIDES = os.path.join(cfg.STATE_DIR, 'app_overrides.json')
_APP_SYNC = {'running': False, 'error': ''}


def _overrides():
    try:
        return json.load(open(APP_OVERRIDES))
    except Exception:
        return {}


def applications():
    """Tracker output (app_tracker.py) with the user's own edits on top (manual status, "done")."""
    try:
        data = json.load(open(APPS_FILE))
    except Exception:
        data = dict(updated='', apps=[])
    ov = _overrides()
    for a in data.get('apps', []):
        o = ov.get(a.get('key'), {})
        if o.get('status'):
            a['auto_status'], a['status'] = a['status'], o['status']
        if o.get('done'):
            a['needs_action'] = False
            a['done'] = True
        a['user_note'] = o.get('note', '')
    data['syncing'], data['sync_error'] = _APP_SYNC['running'], _APP_SYNC['error']
    return data


def update_application(key, body):
    if not key:
        return dict(error='missing key')
    ov = _overrides()
    o = ov.setdefault(key, {})
    for k in ('status', 'done', 'note'):
        if k in body:
            o[k] = body[k]
    json.dump(ov, open(APP_OVERRIDES + '.tmp', 'w'), indent=1, ensure_ascii=False)
    os.replace(APP_OVERRIDES + '.tmp', APP_OVERRIDES)
    return dict(ok=True, override=o)


def start_app_sync():
    if _APP_SYNC['running']:
        return False
    import threading

    def run():
        _APP_SYNC.update(running=True, error='')
        try:
            code, out, err = sh([sys.executable, os.path.join(TOOLS, 'app_tracker.py')], timeout=600)
            if code != 0:
                _APP_SYNC['error'] = (err or out)[-300:]
        finally:
            _APP_SYNC['running'] = False
    threading.Thread(target=run, daemon=True).start()
    return True


def plist_path(label):
    return os.path.expanduser(f'~/Library/LaunchAgents/{label}.plist')


def launchd_state(label):
    code, out, _ = sh(['launchctl', 'list', label])
    if code != 0:
        return dict(enabled=False, running=False, last_exit=None)
    pid = re.search(r'"PID"\s*=\s*(\d+)', out)
    ex = re.search(r'"LastExitStatus"\s*=\s*(-?\d+)', out)
    return dict(enabled=True, running=bool(pid), last_exit=int(ex.group(1)) if ex else None)


def job_running(key):
    """The launchd PID only shows the wrapper; a 'Run now' launch isn't a launchd child, so also check the lock."""
    lock = f'/tmp/jobhunt-{key}.lock/pid'
    try:
        os.kill(int(open(lock).read().strip()), 0)
        return True
    except Exception:
        return False


def interval(label):
    try:
        return int(plistlib.load(open(plist_path(label), 'rb')).get('StartInterval') or 0)
    except Exception:
        return 0


def human_interval(secs):
    if not secs:
        return 'not set'
    if secs % 3600 == 0:
        h = secs // 3600
        return f'every {h} hour' + ('' if h == 1 else 's')
    return f'every {secs // 60} minutes'


def read_runs(limit=2000):
    if not os.path.exists(RUNS):
        return []
    out = []
    with open(RUNS) as f:
        for line in f.readlines()[-limit:]:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def tail(path, n):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8', errors='replace') as f:
        lines = f.readlines()
    return [l.rstrip('\n') for l in lines[-n:]]


def model_state():
    try:
        import urllib.request
        with urllib.request.urlopen('http://127.0.0.1:18080/v1/models', timeout=1.5) as r:
            d = json.load(r)
            return dict(running=True, id=((d.get('data') or [{}])[0].get('id') or 'Qwen3.5-9B').split('/')[-1])
    except Exception:
        return dict(running=False, id=None)


def battery():
    code, out, _ = sh(['pmset', '-g', 'batt'])
    m = re.search(r'(\d+)%', out or '')
    return dict(pct=int(m.group(1)) if m else None, ac=bool(out) and 'AC Power' in out.splitlines()[0])


def applied_rows():
    if not os.path.exists(APPLIED):
        return []
    return list(csv.DictReader(open(APPLIED, encoding='utf-8')))


def drafts():
    status = auto_send.load_status()
    sent_to = {r.get('url', '')[7:].lower() for r in applied_rows() if r.get('url', '').startswith('mailto:')}
    out = []
    files = sorted((f for f in os.listdir(OUT) if BATCH_RE.search(f)), key=lambda f: os.path.getmtime(os.path.join(OUT, f)), reverse=True)
    for fn in files:
        try:
            items = json.load(open(os.path.join(OUT, fn), encoding='utf-8'))
        except Exception:
            continue
        for i, d in enumerate(items):
            st = status.get(f'{fn}#{i}', {})
            s = st.get('status') or ('sent' if (d.get('to') or '').lower() in sent_to else 'pending')
            out.append(dict(id=f'{fn}#{i}', batch=fn, created=datetime.fromtimestamp(os.path.getmtime(os.path.join(OUT, fn))).strftime('%Y-%m-%d %H:%M'),
                            status=s, status_reason=st.get('reason', ''), status_at=st.get('at', ''), auto=bool(st.get('auto')),
                            **{k: d.get(k, '') for k in ('source', 'company', 'role', 'location', 'match', 'person', 'to', 'subject',
                                                          'body', 'source_url', 'post_date', 'post_excerpt', 'domain', 'email_in_post', 'email_found_on', 'attach')}))
    return out


def _easy_apply_today():
    try:
        st = json.load(open(os.path.join(cfg.STATE_DIR, 'easy_apply.json')))
    except Exception:
        return 0
    today = date.today().isoformat()
    return sum(1 for v in st.values() if v.get('status') == 'applied' and v.get('at', '').startswith(today))


def stats(runs, drs):
    today = date.today().isoformat()
    t_runs = [r for r in runs if r.get('at', '').startswith(today)]
    last7 = [(date.today() - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    daily = {d: dict(date=d, posts=0, drafted=0, sent=0, runs=0) for d in last7}
    for r in runs:
        d = r.get('at', '')[:10]
        if d in daily:
            daily[d]['posts'] += r.get('posts', 0) or 0
            daily[d]['drafted'] += r.get('drafted', 0) or 0
            daily[d]['runs'] += 1
    for x in drs:
        if x['status'] == 'sent' and x.get('status_at', '')[:10] in daily:
            daily[x['status_at'][:10]]['sent'] += 1
    per = {}
    for src in ('linkedin_jobs', 'easy_apply', 'dm', 'linkedin_feed', 'x_home', 'himalayas', 'wwr', 'hn', 'linkedin', 'x', 'reddit'):
        rs = [r for r in runs if r.get('source') == src]
        last = rs[-1] if rs else {}
        per[src] = dict(runs=len(rs), posts=sum(r.get('posts', 0) or 0 for r in rs), candidates=sum(r.get('candidates', 0) or 0 for r in rs),
                        drafted=sum(r.get('drafted', 0) or 0 for r in rs), last_status=last.get('status', ''), last_at=last.get('at', ''),
                        last_error=last.get('error', ''))
    filt = Counter()
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    for r in runs:
        if r.get('at', '') >= week_ago:
            for k in ('recruiter', 'location', 'senior', 'self_listing', 'unpaid', 'no_email', 'already_contacted', 'seen_before', 'candidates', 'finder_tried', 'finder_found'):
                filt[k] += r.get(k, 0) or 0
    st = Counter(x['status'] for x in drs)
    emailed = [r for r in applied_rows() if r.get('status', '').startswith('EMAILED')]
    return dict(
        today=dict(runs=len(t_runs), posts=sum(max(0, (r.get('posts', 0) or 0) - (r.get('seen_before', 0) or 0)) for r in t_runs), candidates=sum(r.get('candidates', 0) or 0 for r in t_runs),
                   drafted=sum(r.get('drafted', 0) or 0 for r in t_runs), auto_sent=sum(r.get('auto_sent', 0) or 0 for r in t_runs),
                   errors=sum(1 for r in t_runs if r.get('status') == 'error'), checkpoints=sum(1 for r in t_runs if r.get('status') == 'checkpoint'),
                   sent=sum(1 for x in drs if x['status'] == 'sent' and x.get('status_at', '').startswith(today))),
        drafts=dict(total=len(drs), pending=st.get('pending', 0), sent=st.get('sent', 0), rejected=st.get('rejected', 0),
                    held=st.get('held', 0), failed=st.get('failed', 0) + st.get('skipped', 0)),
        cold_emails_all_time=len(emailed), cold_emails_by_month=dict(Counter(r.get('date', '')[:7] for r in emailed)),
        daily_7d=list(daily.values()), per_source=per, filters_7d=dict(filt),
        auto_sent_today=auto_send.auto_sent_today(),
        easy_apply_today=_easy_apply_today(),
    )


def status():
    runs = read_runs()
    drs = drafts()
    jobs = {}
    for key, j in JOBS.items():
        ld = launchd_state(j['label'])
        secs = interval(j['label'])
        mine = [r for r in runs if r.get('source') in j['sources']]
        last = mine[-1] if mine else None
        nxt = ''
        if ld['enabled'] and last and secs:
            nxt = (datetime.strptime(last['at'], '%Y-%m-%d %H:%M:%S') + timedelta(seconds=secs)).strftime('%Y-%m-%d %H:%M')
        jobs[key] = dict(name=j['name'], desc=j['desc'], enabled=ld['enabled'], running=ld['running'] or job_running(key),
                         last_exit_code=ld['last_exit'], interval_seconds=secs, schedule=human_interval(secs),
                         min_interval=j['min_interval'], max_interval=j['max_interval'], last_run=last, next_run=nxt)
    s = cfg.load()
    try:
        leads = json.load(open(LEADS_NO_EMAIL))[:60]
    except Exception:
        leads = []
    sent_recent = [dict(date=r.get('date'), company=r.get('company'), role=r.get('role'), location=r.get('location'),
                        to=(r.get('url') or '')[7:] if (r.get('url') or '').startswith('mailto:') else '', url=r.get('url'),
                        status=r.get('status'), notes=(r.get('notes') or '')[:160]) for r in applied_rows()[-40:]][::-1]
    return dict(now=time.strftime('%Y-%m-%d %H:%M:%S'), jobs=jobs, model=model_state(), battery=battery(),
                settings=s, settings_text=cfg.describe(s),
                location_options=[dict(key=k, label=l) for k, l in cfg.LOCATION_OPTIONS],
                role_options=[dict(key=k, label=l) for k, l in roles.ROLE_OPTIONS],
                apply_as_options=[dict(key=k, label=l) for k, l in roles.APPLY_AS_OPTIONS],
                stats=stats(runs, drs), runs=runs[-60:][::-1], drafts=drs[:150], leads_no_email=leads,
                sent_recent=sent_recent, checkpoints=[r for r in runs[-200:] if r.get('status') == 'checkpoint'][::-1][:10],
                log_tail=tail(LOG_FILE, 150),
                profile=dict(name=candidate.FULL, email=candidate.EMAIL, home=candidate.city_key(), city=candidate.CITY,
                             is_example=candidate.P['_is_example'] and not os.environ.get('AUTOPILOT_DEMO')))


def set_interval(key, secs):
    j = JOBS[key]
    secs = max(j['min_interval'], min(int(secs), j['max_interval']))
    p = plist_path(j['label'])
    d = plistlib.load(open(p, 'rb'))
    d['StartInterval'] = secs
    plistlib.dump(d, open(p, 'wb'))
    if launchd_state(j['label'])['enabled']:  # reload so the new interval applies; RunAtLoad starts a run
        sh(['launchctl', 'bootout', f"gui/{os.getuid()}/{j['label']}"])
        time.sleep(0.5)
        sh(['launchctl', 'bootstrap', f'gui/{os.getuid()}', p])
    return secs


def parse_id(draft_id):
    fn, _, idx = (draft_id or '').rpartition('#')
    if not BATCH_RE.search(fn) or '/' in fn or not idx.isdigit():
        raise ValueError('bad draft id')
    path = os.path.join(OUT, fn)
    if not os.path.exists(path):
        raise ValueError('batch not found')
    return path, int(idx)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='application/json'):
        data = (json.dumps(body) if not isinstance(body, (str, bytes)) else body)
        data = data.encode('utf-8') if isinstance(data, str) else data
        self.send_response(code)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if 'json' in ctype or 'text' in ctype else ''))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path in ('/', '/index.html'):
                self._send(200, open(UI, encoding='utf-8').read() if os.path.exists(UI) else '<p>dashboard_ui/index.html missing</p>', 'text/html')
            elif u.path == '/favicon.ico':
                self.send_response(204); self.end_headers()
            elif u.path == '/api/status':
                self._send(200, status())
            elif u.path == '/api/applications':
                self._send(200, applications())
            elif u.path == '/api/log':
                n = int(parse_qs(u.query).get('lines', ['600'])[0])
                self._send(200, dict(lines=tail(LOG_FILE, min(n, 5000))))
            else:
                self._send(404, dict(error='not found'))
        except Exception as e:
            self._send(500, dict(error=f'{type(e).__name__}: {e}'))

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        n = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(n) or b'{}') if n else {}
        except Exception:
            body = {}
        try:
            key = q.get('job', [''])[0]
            if u.path == '/api/toggle':
                j = JOBS[key]
                if body.get('enabled'):
                    sh(['launchctl', 'bootstrap', f'gui/{os.getuid()}', plist_path(j['label'])])
                else:
                    sh(['launchctl', 'bootout', f"gui/{os.getuid()}/{j['label']}"])
                    sh(['pkill', '-f', 'draft_local.py' if key == 'local' else 'draft_social.py'])
                    other = 'social' if key == 'local' else 'local'
                    if not job_running(other):  # free the model's RAM unless the other job still needs it
                        sh([sys.executable, os.path.join(TOOLS, 'local_llm.py'), 'stop'])
                self._send(200, launchd_state(j['label']))
            elif u.path == '/api/run-now':
                j = JOBS[key]
                if job_running(key):
                    return self._send(200, dict(started=False, reason='already running'))
                subprocess.Popen(['/bin/bash', os.path.join(TOOLS, j['script'])], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, cwd=ROOT)
                self._send(200, dict(started=True))
            elif u.path == '/api/interval':
                self._send(200, dict(seconds=set_interval(key, body.get('seconds', 1800))))
            elif u.path == '/api/applications/sync':
                self._send(200, dict(started=start_app_sync()))
            elif u.path == '/api/applications/update':
                self._send(200, update_application(body.get('key'), body))
            elif u.path == '/api/settings':
                self._send(200, dict(settings=cfg.save(body), settings_text=cfg.describe()))
            elif u.path == '/api/draft/send':
                path, idx = parse_id(body.get('id'))
                st, msg = auto_send.send_one(path, idx, auto=False)
                self._send(200, dict(status=st, message=msg))
            elif u.path == '/api/draft/reject':
                path, idx = parse_id(body.get('id'))
                auto_send.reject(path, idx, body.get('reason') or 'rejected from dashboard')
                self._send(200, dict(status='rejected'))
            elif u.path == '/api/draft/lint':
                path, idx = parse_id(body.get('id'))
                tmp = f'/tmp/jobhunt-lint-{int(time.time() * 1000)}.json'
                json.dump([json.load(open(path, encoding='utf-8'))[idx]], open(tmp, 'w'), ensure_ascii=False)
                _, out, err = sh([sys.executable, os.path.join(TOOLS, 'lint_drafts.py'), tmp, '--exclude', path], timeout=60)
                self._send(200, dict(output=(out + ('\n' + err if err else '')).strip()))
            else:
                self._send(404, dict(error='not found'))
        except KeyError:
            self._send(400, dict(error='unknown job'))
        except ValueError as e:
            self._send(400, dict(error=str(e)))
        except Exception as e:
            self._send(500, dict(error=f'{type(e).__name__}: {e}'))


if __name__ == '__main__':
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
