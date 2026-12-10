#!/usr/bin/env python3
"""Try the dashboard in one minute with fake data. Nothing is sent, nothing touches your real files.

    python3 scripts/demo.py            # then open http://127.0.0.1:8790

Uses the fictional example profile (Aarav Mehta) and a throwaway folder in your temp directory. The drafts you see
are written by the real template writer from made-up job posts, so they show exactly what your emails will look like.
"""
import csv, json, os, random, subprocess, sys, tempfile, time
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = tempfile.mkdtemp(prefix='autopilot-demo-')
ENV = dict(os.environ, AUTOPILOT_PROFILE=os.path.join(ROOT, 'profile.example.json'), AUTOPILOT_DATA=os.path.join(BASE, 'data'),
           AUTOPILOT_STATE=os.path.join(BASE, 'state'), AUTOPILOT_DEMO='1', AUTOPILOT_PORT=os.environ.get('AUTOPILOT_PORT', '8790'))
os.environ.update(ENV)
os.makedirs(ENV['AUTOPILOT_STATE'], exist_ok=True)
sys.path.insert(0, os.path.join(ROOT, 'autopilot'))

import judge  # noqa: E402
import settings as cfg  # noqa: E402
from common import APPLIED, OUT  # noqa: E402

random.seed(7)
judge.OUT = OUT
cfg.save(dict(locations=['remote', 'pune'], easy_apply=True, dm_enabled=True))
s = cfg.load()

POSTS = [
    ('hn', 'Lumen Health', 'Backend Engineer', 'Lumen Health (YC) | Backend Engineer | Remote (India ok) | Node, Postgres, queues. 1-3 years. Email jobs@lumenhealth.dev'),
    ('linkedin', 'Quillstack', 'Founding Engineer', "We're hiring a Founding Engineer at Quillstack, remote across India. TypeScript, Node, React. Send your resume to founders@quillstack.io"),
    ('himalayas', 'Orbitly', 'AI Engineer', 'Orbitly is hiring an AI Engineer, fully remote, India timezone. RAG, evals, Python. Apply: hiring@orbitly.ai'),
    ('x', 'Pinecraft', 'Junior Full Stack Developer', "we're hiring a junior full stack developer, freshers welcome, remote india. react + node. mail careers@pinecraft.app"),
    ('reddit', 'Tidewater Labs', 'Software Engineer', '[Hiring] Software Engineer at Tidewater Labs, Pune hybrid, 0-2 years, Python/FastAPI. jobs@tidewaterlabs.com'),
]
drafts = []
for src, company, title, text in POSTS:
    post = dict(source=src, company=company, title=title, text=text, email=judge.extract_email(text),
                match=judge.location_match(text, s) or 'remote', url=f'https://example.com/{company.lower().replace(" ", "")}', created=date.today().isoformat())
    d, why = judge.draft_template(post, src, s)
    if d:
        drafts.append(d)
batch = judge.write_batch(OUT, 'linkedin', drafts)

# a week of runs
now = datetime.now()
with open(os.path.join(ENV['AUTOPILOT_STATE'], 'runs.jsonl'), 'w') as f:
    for day in range(7, -1, -1):
        for src in ('hn', 'himalayas', 'wwr', 'linkedin_jobs', 'linkedin', 'reddit', 'easy_apply', 'dm'):
            at = (now - timedelta(days=day, hours=random.randint(0, 6))).strftime('%Y-%m-%d %H:%M:%S')
            posts = random.randint(20, 140)
            cand = random.randint(0, 4)
            f.write(json.dumps(dict(at=at, source=src, status='ok', error='', drafted=cand if src not in ('easy_apply', 'dm') else 0,
                                    auto_sent=random.randint(0, 9) if src in ('easy_apply', 'dm') else 0, batch='', seconds=random.randint(20, 400),
                                    posts=posts, candidates=cand, seen_before=posts // 2, location=random.randint(3, 30),
                                    senior=random.randint(2, 20), recruiter=random.randint(0, 8), unpaid=random.randint(0, 3),
                                    no_email=random.randint(0, 6), already_contacted=random.randint(0, 3))) + '\n')

# applications log + tracker view
companies = ['Brightloop', 'Calyx AI', 'Dunemark', 'Emberline', 'Fernway', 'Gridhaus', 'Halcyon Pay', 'Ironleaf', 'Juniper Ops',
             'Keystone Cloud', 'Lattice Bio', 'Meridian AI', 'Northstar Data', 'Oakridge Labs', 'Parallax HQ']
rows, apps = [], []
for i, c in enumerate(companies):
    d = (date.today() - timedelta(days=random.randint(0, 12))).isoformat()
    channel = random.choice(['email', 'easy_apply', 'easy_apply', 'dm'])
    status = random.choice(['sent', 'sent', 'sent', 'viewed', 'replied', 'rejected', 'next_step'] if channel != 'dm' else ['sent'])
    url = f'mailto:jobs@{c.lower().replace(" ", "")}.dev' if channel == 'email' else 'https://www.linkedin.com/jobs/view/0/'
    csv_status = dict(email='EMAILED', easy_apply='SUBMITTED', dm='DM_SENT')[channel]
    rows.append([d, c, random.choice(['Backend Engineer', 'AI Engineer', 'Software Engineer', 'Full Stack Engineer']), 'Remote', url, '', csv_status, channel])
    apps.append(dict(id=i, key=f'{d}|{c}', date=d, company=c, role=rows[-1][2], location='Remote', channel=channel, to=url[7:] if channel == 'email' else '',
                     domain='', url=url, csv_status=csv_status, status=status, events=[], needs_action=status in ('replied', 'next_step'),
                     action=('They replied: re: ' + rows[-1][2].lower()) if status in ('replied', 'next_step') else ''))
with open(APPLIED, 'a', newline='', encoding='utf-8') as f:
    csv.writer(f).writerows(rows)
json.dump(dict(updated=time.strftime('%Y-%m-%d %H:%M'), apps=apps), open(os.path.join(ENV['AUTOPILOT_STATE'], 'applications.json'), 'w'))
open(os.path.join(OUT, 'local-run.log'), 'w').write(''.join(
    f"{(now - timedelta(minutes=10 * i)).strftime('%Y-%m-%d %H:%M')} | {src}: ok | posts {random.randint(20, 140)}, candidates {random.randint(0, 3)}, drafted 0, auto-sent 0\n"
    for i, src in enumerate(['hn', 'himalayas', 'wwr', 'linkedin_jobs', 'linkedin', 'reddit'] * 3)))

print(f'Demo data in {BASE}')
print(f"{len(drafts)} drafts written by the real template writer. Dashboard: http://127.0.0.1:{ENV['AUTOPILOT_PORT']}  (Ctrl+C to stop)")
try:
    subprocess.run([sys.executable, os.path.join(ROOT, 'autopilot', 'dashboard_server.py')], env=ENV)
except KeyboardInterrupt:
    pass
