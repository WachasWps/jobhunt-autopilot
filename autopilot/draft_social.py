#!/usr/bin/env python3
"""LinkedIn / X / Reddit lead pipeline through your REAL logged-in Chrome (mcp_browser.Browser, the same
Agent360 browser-mcp server Claude Code uses). Same rule filters, model judgement, guarded auto-send and
run records as draft_local.py. Never posts, follows, likes, comments or applies on those sites.

LinkedIn and X can restrict an account for scripted access, even read-only. Run it only on your own account and
at your own risk (see the README). The one rule that can't be switched off: a captcha, login wall or "unusual activity"
page stops that platform for the run, no retry (social_sources.Checkpoint).

  .venv/bin/python3 autopilot/draft_social.py [--limit 4] [--platforms linkedin,x,reddit]
"""
import os, sys, time, traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auto_send, finder, judge, local_llm
import settings as cfg
from common import OUT, company_domain, contacted_index, lookup
from mcp_browser import Browser
from social_sources import FETCHERS, Checkpoint

judge.OUT = OUT


def run_platform(browser, platform, index, limit, s):
    t0 = time.time()
    counts, drafted, batch, sent = {}, [], '', 0
    try:
        posts = FETCHERS[platform](browser)
    except Checkpoint as e:
        judge.record_run(platform, {}, 0, status='checkpoint', error=str(e), seconds=time.time() - t0)
        return 'checkpoint'
    except Exception as e:
        judge.record_run(platform, {}, 0, status='error', error=f'fetch: {type(e).__name__}: {e}', seconds=time.time() - t0)
        return 'error'
    try:
        seen = judge.load_seen()
        candidates, counts = judge.triage(posts, index, lookup, company_domain, s, seen, find_fn=finder.find_email,
                                          find_budget=60 if platform == 'linkedin_jobs' else 8)
        for post in candidates:
            if len(drafted) >= limit:
                break
            try:
                d, verdict = judge.write_draft(local_llm, post, post.get('source') or platform, s)
            except Exception:
                seen[post['key']] = dict(verdict='error', shash=cfg.settings_hash(s), at=time.strftime('%Y-%m-%d %H:%M'), source=platform)
                continue
            seen[post['key']] = dict(verdict='drafted' if d else 'model_no', reason=(verdict or {}).get('reason', '')[:200],
                                     shash=cfg.settings_hash(s), at=time.strftime('%Y-%m-%d %H:%M'), source=platform)
            if d:
                drafted.append(d)
        local_llm.stop()  # free ~6 GB right away; the next platform's browser fetch takes minutes
        judge.save_seen(seen)
        if drafted:
            batch = judge.write_batch(OUT, platform, drafted)
            try:
                sent = auto_send.process_batch(batch)
            except Exception as e:  # a sending problem must not fail the whole source or the next ones
                judge.log(OUT, f'auto-send error (drafts kept for the next run): {type(e).__name__}: {e}')
                sent = 0
        judge.record_run(platform, counts, len(drafted), batch=batch, auto_sent=sent, seconds=time.time() - t0)
        return 'ok'
    except Exception as e:
        judge.record_run(platform, counts, len(drafted), status='error', error=f'{type(e).__name__}: {e}',
                         batch=batch, auto_sent=sent, seconds=time.time() - t0)
        traceback.print_exc()
        return 'error'


def main(limit, platforms):
    s = cfg.load()
    platforms = [p for p in platforms if s['sources'].get(p, True)]
    if not platforms:
        judge.record_run('social', {}, 0, status='disabled')
        return
    index = contacted_index()
    results = {}
    try:
        with Browser() as browser:
            for p in platforms:
                results[p] = run_platform(browser, p, index, limit, s)
                time.sleep(3)
    except Exception as e:
        judge.record_run('social', {}, 0, status='error', error=f'browser: {type(e).__name__}: {e}')
    finally:
        local_llm.stop()
    if results and all(v == 'checkpoint' for v in results.values()):
        judge.log(OUT, 'ALL platforms hit a checkpoint this run. Check your LinkedIn/X/Reddit accounts by hand.')


if __name__ == '__main__':
    limit = int(sys.argv[sys.argv.index('--limit') + 1]) if '--limit' in sys.argv else 4
    platforms = sys.argv[sys.argv.index('--platforms') + 1].split(',') if '--platforms' in sys.argv else ['linkedin_jobs', 'linkedin_feed', 'x_home', 'linkedin', 'x', 'reddit']
    from mcp_browser import run_and_exit
    run_and_exit(lambda: main(limit, platforms))
