#!/usr/bin/env python3
"""No-browser lead pipeline (zero Claude tokens). Sources: the HN "Who is hiring" thread, Himalayas (remote jobs
the board marks as open to India + IST) and We Work Remotely. LinkedIn is never read here: LinkedIn/X/Reddit
go through your real Chrome only (draft_social.py). Rule filters from judge.py (location from the dashboard
settings, seniority, recruiters, already contacted, already judged); posts without an email go to finder.py,
which looks up the address the company publishes on its own site or job page. The local model judges fit
and drafts, then auto-send sends what passes the guards if auto-send is on. Each source appends one record
to state/runs.jsonl for the dashboard.

  python3 autopilot/draft_local.py [--limit 6] [--only hn|himalayas|wwr]
"""
import os, sys, time, traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auto_send, finder, judge, local_llm
import settings as cfg
from common import OUT, company_domain, contacted_index, lookup
from fetch_boards import fetch_himalayas, fetch_wwr
from fetch_hn import fetch

judge.OUT = OUT


def _hn():
    return [dict(p, source='hn', headline='') for p in fetch()]


# (name, fetch, finder lookups per run). LinkedIn Jobs is NOT here: anything LinkedIn goes through your real Chrome (draft_social.py).
SOURCES = [('hn', _hn, 12), ('himalayas', fetch_himalayas, 20), ('wwr', fetch_wwr, 15)]


def run_source(name, fetch_fn, limit, s, model, budget=15):
    t0 = time.time()
    counts, drafted, batch, sent = {}, [], '', 0
    try:
        posts = fetch_fn()
        seen = judge.load_seen()
        candidates, counts = judge.triage(posts, contacted_index(), lookup, company_domain, s, seen,
                                          find_fn=finder.find_email, find_budget=budget)
        judge.save_seen(seen)
        for post in candidates:
            if len(drafted) >= limit:
                break
            if s.get('writer', 'template') == 'local_model' and not model['up']:
                local_llm.start()
                model['up'] = True
            try:
                d, verdict = judge.write_draft(local_llm, post, name, s)
            except Exception:
                seen[post['key']] = dict(verdict='error', shash=cfg.settings_hash(s), at=time.strftime('%Y-%m-%d %H:%M'), source=name)
                continue
            seen[post['key']] = dict(verdict='drafted' if d else 'model_no', reason=(verdict or {}).get('reason', '')[:200],
                                     shash=cfg.settings_hash(s), at=time.strftime('%Y-%m-%d %H:%M'), source=name)
            if d:
                drafted.append(d)
        if model['up']:
            local_llm.stop()  # free ~6 GB before the next source's slow fetch + email lookups
            model['up'] = False
        judge.save_seen(seen)
        if drafted:
            batch = judge.write_batch(OUT, name, drafted)
            try:
                sent = auto_send.process_batch(batch)
            except Exception as e:  # a sending problem must not fail the whole source or the next ones
                judge.log(OUT, f'auto-send error (drafts kept for the next run): {type(e).__name__}: {e}')
                sent = 0
        judge.record_run(name, counts, len(drafted), batch=batch, auto_sent=sent, seconds=time.time() - t0)
    except Exception as e:
        judge.record_run(name, counts, len(drafted), status='error', error=f'{type(e).__name__}: {e}',
                         batch=batch, auto_sent=sent, seconds=time.time() - t0)
        traceback.print_exc()


def main(limit, only=None):
    s = cfg.load()
    model = dict(up=False)
    try:
        for name, fn, budget in SOURCES:
            if only and name != only:
                continue
            if not s['sources'].get(name, True):
                judge.record_run(name, {}, 0, status='disabled')
                continue
            run_source(name, fn, limit, s, model, budget)
    finally:
        local_llm.stop()


if __name__ == '__main__':
    limit = int(sys.argv[sys.argv.index('--limit') + 1]) if '--limit' in sys.argv else 6
    only = sys.argv[sys.argv.index('--only') + 1] if '--only' in sys.argv else None
    main(limit, only)
